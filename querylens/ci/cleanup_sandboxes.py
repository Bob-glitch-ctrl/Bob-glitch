#!/usr/bin/env python3
"""Delete QueryLens sandboxes on IBM Cloud Code Engine (CI safety net and manual cleanup).

Sandboxes are Code Engine apps named `ql-<sha1(repo)[:8]>-pr<N>-<random6>` with a secret `<name>-tok`
(the naming rule is shared with querylens/tools/sandbox_tools.py).

Usage:
  cleanup_sandboxes.py --repo owner/name --pr 42       # sandboxes of one pull request
  cleanup_sandboxes.py --older-than-minutes 30         # every sandbox past its TTL (any repo)
  Both flags can be combined; a sandbox is deleted when it matches any selector.
  --dry-run lists what would be deleted. Exit code 0 on success, 1 when any deletion failed, 2 on usage error.

Environment (never printed): IBMCLOUD_API_KEY, CE_REGION, CE_PROJECT_ID.
Only apps and secrets that match the sandbox naming rule are ever touched, and orphan `ql-*-tok` secrets
(app already gone) are removed too. Standard library only, so CI needs no pip install.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

IAM_URL = "https://iam.cloud.ibm.com/identity/token"
NAME_RE = re.compile(r"^ql-(?P<repo>[0-9a-f]{8})-pr(?P<pr>[0-9]{1,9})-[a-z0-9]{6}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
TIMEOUT = 30


def repo_hash(repo: str) -> str:
    return hashlib.sha1(repo.lower().encode()).hexdigest()[:8]  # naming only, not security-relevant


class CodeEngine:
    def __init__(self, api_key: str, region: str, project_id: str):
        self.base = "https://api.%s.codeengine.cloud.ibm.com/v2/projects/%s" % (region, project_id)
        self._api_key = api_key
        self._token: Optional[str] = None

    def _call(self, method: str, url: str, data: Optional[bytes] = None, headers: Optional[Dict[str, str]] = None) -> Tuple[int, Any]:
        req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # noqa: S310 - https URLs only
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read() or b"{}")
            except ValueError:
                return exc.code, {}

    def token(self) -> str:
        """Return a valid IAM token, fetching one if the cache is empty (call _invalidate_token() to force refresh)."""
        if self._token is None:
            body = urllib.parse.urlencode({
                "grant_type": "urn:ibm:params:oauth:grant-type:apikey", "apikey": self._api_key}).encode()
            status, data = self._call("POST", IAM_URL, body, {"Content-Type": "application/x-www-form-urlencoded",
                                                              "Accept": "application/json"})
            if status != 200 or "access_token" not in data:
                raise SystemExit("IAM token exchange failed (HTTP %s)." % status)
            self._token = data["access_token"]
        return self._token

    def _invalidate_token(self) -> None:
        """Force the next token() call to fetch a fresh token from IAM."""
        self._token = None

    def request(self, method: str, path: str, query: Optional[Dict[str, Any]] = None) -> Tuple[int, Any]:
        url = self.base + path + ("?" + urllib.parse.urlencode(query) if query else "")
        status, data = 500, {}
        for attempt in range(3):
            headers = {"Authorization": "Bearer " + self.token(), "Accept": "application/json"}
            try:
                status, data = self._call(method, url, headers=headers)
            except (urllib.error.URLError, TimeoutError):
                status, data = 599, {}
            # Refresh the IAM token and retry once on 401 (token expired mid-sweep).
            if status == 401 and attempt < 2:
                self._invalidate_token()
                continue
            if status < 500:
                break
            time.sleep(1 + attempt)
        return status, data

    def list_all(self, path: str, key: str) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        start: Optional[str] = None
        for _ in range(20):
            query: Dict[str, Any] = {"limit": 100}
            if start:
                query["start"] = start
            status, data = self.request("GET", path, query)
            if status != 200:
                raise SystemExit("Listing %s failed (HTTP %s)." % (path, status))
            items.extend(i for i in data.get(key, []) if isinstance(i, dict))
            start = (data.get("next") or {}).get("start")
            if not start:
                break
        return items


def _age_minutes(created_at: Optional[str], now: datetime) -> Optional[float]:
    if not created_at:
        return None
    try:
        ts = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return (now - ts).total_seconds() / 60


def select_targets(apps: List[Dict[str, Any]], secrets_: List[Dict[str, Any]], repo: Optional[str], pr: Optional[int],
                   older_than: Optional[float], now: Optional[datetime] = None) -> Tuple[List[str], List[str]]:
    """Return (app names, secret names) to delete. Pure function, unit tested."""
    now = now or datetime.now(timezone.utc)
    wanted_hash = repo_hash(repo) if repo else None
    app_names: List[str] = []
    for app in apps:
        name = app.get("name", "")
        m = NAME_RE.match(name)
        if not m:
            continue
        by_pr = wanted_hash is not None and pr is not None and m.group("repo") == wanted_hash and int(m.group("pr")) == pr
        age = _age_minutes(app.get("created_at"), now)
        by_age = older_than is not None and age is not None and age >= older_than
        if by_pr or by_age:
            app_names.append(name)

    secret_names = [a + "-tok" for a in app_names]
    live = {a.get("name") for a in apps}
    for sec in secrets_:  # orphans: token secret whose app no longer exists
        name = sec.get("name", "")
        base = name[:-4] if name.endswith("-tok") else ""
        m = NAME_RE.match(base)
        if not m or base in live or name in secret_names:
            continue
        age = _age_minutes(sec.get("created_at"), now)
        by_pr = wanted_hash is not None and pr is not None and m.group("repo") == wanted_hash and int(m.group("pr")) == pr
        by_age = older_than is not None and age is not None and age >= older_than
        if by_pr or by_age:
            secret_names.append(name)
    return app_names, secret_names


def run(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo", help="owner/name; requires --pr")
    p.add_argument("--pr", type=int, help="pull request number; requires --repo")
    p.add_argument("--older-than-minutes", type=float, help="delete sandboxes at least this old (TTL safety net)")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)

    if (args.repo is None) != (args.pr is None):
        p.error("--repo and --pr must be given together")
    if args.repo and not REPO_RE.match(args.repo):
        p.error("--repo must look like owner/name")
    if args.pr is not None and not 1 <= args.pr <= 999_999_999:
        p.error("--pr must be a positive integer")
    if args.repo is None and args.older_than_minutes is None:
        p.error("give --repo and --pr, or --older-than-minutes")

    env = {k: os.environ.get(k, "") for k in ("IBMCLOUD_API_KEY", "CE_REGION", "CE_PROJECT_ID")}
    missing = [k for k, v in env.items() if not v]
    if missing:
        print("Missing environment variables: " + ", ".join(missing), file=sys.stderr)
        return 2

    ce = CodeEngine(env["IBMCLOUD_API_KEY"], env["CE_REGION"], env["CE_PROJECT_ID"])
    apps = ce.list_all("/apps", "apps")
    secrets_ = ce.list_all("/secrets", "secrets")
    app_names, secret_names = select_targets(apps, secrets_, args.repo, args.pr, args.older_than_minutes)

    print("sandbox apps to delete: %d, secrets: %d" % (len(app_names), len(secret_names)))
    failures = 0
    for kind, names in (("apps", app_names), ("secrets", secret_names)):
        for name in names:
            if args.dry_run:
                print("would delete %s/%s" % (kind, name))
                continue
            status, _ = ce.request("DELETE", "/%s/%s" % (kind, name))
            ok = status in (200, 202, 204, 404)  # 404: already gone
            failures += 0 if ok else 1
            print("%s %s/%s (HTTP %s)" % ("deleted" if ok else "FAILED", kind, name, status))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(run())
