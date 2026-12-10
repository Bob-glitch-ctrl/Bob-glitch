#!/usr/bin/env python3
"""Collect PR context from GitHub and write querylens_input.json for the agent runner.

Reads from environment variables set by the GitHub Actions workflow:
  GH_TOKEN   - GITHUB_TOKEN (read-only checkout token; enough to read diff/files)
  PR_REPO    - owner/name
  PR_NUMBER  - pull request number
  BASE_SHA   - base commit SHA
  HEAD_SHA   - head commit SHA

Writes querylens_input.json in the working directory.
Standard library only (no pip install required).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request

GH_API = "https://api.github.com"
# Extensions that may contain SQL or ORM code.
SQL_EXTENSIONS = {".sql", ".py", ".java", ".kt", ".ts", ".js", ".prisma"}
# Schema / migration path patterns (checked via str.find, not glob).
SCHEMA_PATH_TOKENS = ("migration", "schema", "flyway", "liquibase", "db/migrate",
                      "alembic", "dbmate", ".prisma")
# Config / dependency files the detector reads.
CONFIG_FILES = {
    "requirements.txt", "Pipfile", "pyproject.toml", "setup.cfg",
    "build.gradle", "pom.xml", "package.json", "yarn.lock",
    "Gemfile", "go.mod",
}


def _gh(token: str, path: str) -> dict:
    url = GH_API + path
    req = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310
        return json.loads(r.read().decode())


def _gh_paginated_files(token: str, pr_path: str) -> list[dict]:
    """Return all changed files for a PR, paginating through the GitHub files API (default: 30/page)."""
    items: list[dict] = []
    page = 1
    while True:
        batch = _gh(token, pr_path + "/files?per_page=100&page=%d" % page)
        if not isinstance(batch, list) or not batch:
            break
        items.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return items


def _gh_text(token: str, path: str) -> str:
    url = GH_API + path
    req = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github.diff",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310
        return r.read().decode("utf-8", errors="replace")


def _read_local(path: str) -> str:
    """Read a file from the checked-out repo; return empty string on error."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _is_schema_or_migration(path: str) -> bool:
    lower = path.lower()
    return any(tok in lower for tok in SCHEMA_PATH_TOKENS)


def _is_sql_related(path: str) -> bool:
    ext = "." + path.rsplit(".", 1)[-1].lower() if "." in path else ""
    return ext in SQL_EXTENSIONS or _is_schema_or_migration(path)


def _git_diff_stat() -> list[str]:
    """Return a list of file paths changed between BASE_SHA and HEAD_SHA."""
    base = os.environ.get("BASE_SHA", "")
    head = os.environ.get("HEAD_SHA", "")
    if not base or not head:
        return []
    try:
        out = subprocess.check_output(
            ["git", "diff", "--name-only", base, head], text=True, timeout=30)
        return [p.strip() for p in out.splitlines() if p.strip()]
    except subprocess.SubprocessError:
        return []


def main() -> None:
    token = os.environ.get("GH_TOKEN", "")
    repo = os.environ.get("PR_REPO", "")
    pr_number_str = os.environ.get("PR_NUMBER", "")

    if not token or not repo or not pr_number_str:
        print("collect_pr_context: missing GH_TOKEN, PR_REPO or PR_NUMBER", file=sys.stderr)
        sys.exit(1)

    pr_number = int(pr_number_str)
    pr_path = "/repos/%s/pulls/%s" % (repo, pr_number)

    # --- diff (unified diff text, capped at 1 MB) ---
    diff_truncated = False
    try:
        diff = _gh_text(token, pr_path)
        if len(diff) > 1_000_000:
            diff_truncated = True
            diff = diff[:1_000_000] + "\n... (truncated)"
    except Exception as exc:
        print("collect_pr_context: failed to fetch diff: %s" % exc, file=sys.stderr)
        diff = ""

    # --- changed file list (paginated: GitHub returns at most 30 per page by default) ---
    try:
        pr_files_data = _gh_paginated_files(token, pr_path)
        changed_files = [f["filename"] for f in pr_files_data if isinstance(f, dict) and "filename" in f]
    except Exception:
        changed_files = _git_diff_stat()

    sql_related = [p for p in changed_files if _is_sql_related(p)]
    schema_files = [p for p in changed_files if _is_schema_or_migration(p)]

    # --- local file contents: config/dependency files + schema files ---
    files_content: list[dict] = []
    seen: set[str] = set()

    # Config / dependency files (for engine detection)
    for path in changed_files:
        name = path.rsplit("/", 1)[-1]
        if name in CONFIG_FILES and path not in seen:
            seen.add(path)
            content = _read_local(path)
            if content:
                files_content.append({"path": path, "content": content})

    # Schema / migration files (for schema extraction)
    for path in schema_files:
        if path not in seen:
            seen.add(path)
            content = _read_local(path)
            if content:
                files_content.append({"path": path, "content": content})

    # SQL / ORM source files (for query extraction).
    # BUG-01 fix: without these, extract_queries falls back to diff reconstruction which
    # loses class/method context, causing ORM detection to fail entirely.
    MAX_FILE_BYTES = 200_000
    MAX_TOTAL_BYTES = 2_000_000
    total_bytes = sum(len(f["content"].encode()) for f in files_content)
    for path in sql_related:
        if path not in seen and total_bytes < MAX_TOTAL_BYTES:
            seen.add(path)
            content = _read_local(path)
            if content:
                content = content[:MAX_FILE_BYTES]
                files_content.append({"path": path, "content": content})
                total_bytes += len(content.encode())

    result = {
        "repo": repo,
        "pr_number": pr_number,
        "diff": diff,
        "diff_truncated": diff_truncated,
        "changed_files": changed_files,
        "sql_related_files": sql_related,
        "schema_files_changed": schema_files,
        "files": files_content,
    }

    with open("querylens_input.json", "w") as fh:
        json.dump(result, fh)

    if diff_truncated:
        print("collect_pr_context: warning: diff was truncated to 1 MB; SQL changes in later files may be missed",
              file=sys.stderr)
    print("collect_pr_context: wrote querylens_input.json (%d changed files, %d sql-related, %d files with content)"
          % (len(changed_files), len(sql_related), len(files_content)))


if __name__ == "__main__":
    main()
