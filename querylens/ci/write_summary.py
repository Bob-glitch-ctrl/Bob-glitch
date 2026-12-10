#!/usr/bin/env python3
"""Write a GitHub Actions job summary from querylens_output.json.

Prints Markdown to stdout; the caller redirects it to $GITHUB_STEP_SUMMARY.
Standard library only.
"""
import json
import sys


def _extract_reply(result: dict) -> str:
    """Walk the nested Orchestrate result with multiple fallback paths and log on failure."""
    for path in [
        ["result", "data", "message", "content", 0, "text"],
        ["result", "message", "content"],
        ["message", "content"],
    ]:
        node = result
        try:
            for key in path:
                node = node[key]
            if isinstance(node, str) and node:
                return node
        except (KeyError, TypeError, IndexError):
            continue
    # Log the top-level keys so developers can diagnose API schema changes.
    print("write_summary: could not extract reply text; result keys: %s"
          % str(list(result.keys()))[:200], file=sys.stderr)
    return ""


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else "querylens_output.json"

    try:
        with open(path) as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print("## QueryLens")
        print("> Could not read output file: %s" % exc)
        return

    status = data.get("status", "unknown")
    repo = data.get("repo", "")
    pr = data.get("pr_number", "")
    run_id = data.get("run_id", "")

    if status == "skipped":
        reason = data.get("reason", "")
        print("## QueryLens")
        print("> **Skipped:** %s" % reason)
        return

    # Extract the agent reply text if available.
    reply = _extract_reply(data.get("result") or {})

    if status == "timeout":
        print("## QueryLens")
        print("> **Warning:** the run timed out before completing (run_id `%s`). "
              "Sandbox cleanup will still run." % run_id)
        return

    if status == "failed":
        print("## QueryLens")
        print("> **Run failed** (run_id `%s`). See the Actions log for details." % run_id)
        if reply:
            print()
            print("<details><summary>Agent reply</summary>\n")
            print(reply)
            print("\n</details>")
        return

    # completed (or unknown — emit what we have)
    print("## QueryLens")
    if repo and pr:
        print("Review for **%s** PR #%s (run_id `%s`)" % (repo, pr, run_id))
    if reply:
        print()
        print(reply)
    elif status not in ("completed",):
        print("> Status: `%s` — no reply text available." % status)


if __name__ == "__main__":
    main()
