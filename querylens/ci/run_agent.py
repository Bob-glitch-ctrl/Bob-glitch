#!/usr/bin/env python3
"""Start a QueryLens run via the Orchestrate Runs API and poll to completion.

The agent is `querylens_supervisor`. The input JSON (written by collect_pr_context.py)
is sent as the message content. On completion the run result is written to the output
JSON file.

Environment variables (set as GitHub secrets in the workflow):
  ORCHESTRATE_URL       - base URL of the hosted Orchestrate instance (no trailing slash)
  ORCHESTRATE_API_KEY   - Orchestrate API key; exchanged for a short-lived token

Usage:
  python run_agent.py --input querylens_input.json --output querylens_output.json
                      [--poll-timeout 2100]

Exit codes:
  0  run completed (the agent run itself may contain a semantic error; check status in output)
  1  network error, auth error, or timeout
Standard library only.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

AGENT_NAME = "querylens_supervisor"
IAM_URL = "https://iam.cloud.ibm.com/identity/token"
POLL_INTERVAL_SECONDS = 10
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}


def _post(url: str, token: str, body: dict, timeout: int = 60) -> dict:
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")[:500]
        raise SystemExit("POST %s failed (HTTP %s): %s" % (url, exc.code, body_text)) from exc


def _get(url: str, token: str, timeout: int = 30) -> dict:
    req = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")[:500]
        raise SystemExit("GET %s failed (HTTP %s): %s" % (url, exc.code, body_text)) from exc


def _iam_token_with_expiry(api_key: str) -> tuple[str, float]:
    """Exchange an API key for a short-lived IAM token; return (token, monotonic_expiry_time)."""
    body = urllib.parse.urlencode({
        "grant_type": "urn:ibm:params:oauth:grant-type:apikey",
        "apikey": api_key,
    }).encode()
    req = urllib.request.Request(IAM_URL, data=body, method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310
            data = json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")[:300]
        raise SystemExit("IAM token exchange failed (HTTP %s): %s" % (exc.code, body_text)) from exc
    if "access_token" not in data:
        raise SystemExit("IAM response missing access_token: " + json.dumps(data)[:300])
    expires_in = int(data.get("expires_in", 3600))
    return data["access_token"], time.monotonic() + expires_in


def _iam_token(api_key: str) -> str:
    """Exchange an Orchestrate API key for a short-lived IAM/MCSP token."""
    return _iam_token_with_expiry(api_key)[0]


def _resolve_agent_id(base: str, token: str, name: str) -> str:
    """Look up the agent UUID from the agents list by name."""
    data = _get(base + "/agents", token, timeout=30)
    agents = data if isinstance(data, list) else data.get("agents", data.get("items", []))
    for a in agents:
        if isinstance(a, dict) and a.get("name") == name:
            return a["id"]
    raise SystemExit("Agent '%s' not found in Orchestrate environment. "
                     "Run import-all.sh to deploy it first." % name)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True, help="Path to querylens_input.json")
    p.add_argument("--output", required=True, help="Path to write querylens_output.json")
    p.add_argument("--poll-timeout", type=int, default=2100,
                   help="Max seconds to wait for run completion (default: 2100 = 35 min)")
    args = p.parse_args()

    orchestrate_url = os.environ.get("ORCHESTRATE_URL", "").rstrip("/")
    api_key = os.environ.get("ORCHESTRATE_API_KEY", "")

    if not orchestrate_url:
        raise SystemExit("ORCHESTRATE_URL environment variable is not set.")
    if not api_key:
        raise SystemExit("ORCHESTRATE_API_KEY environment variable is not set.")

    with open(args.input) as fh:
        input_data = json.load(fh)

    print("run_agent: authenticating …")
    token, token_expires = _iam_token_with_expiry(api_key)

    base = orchestrate_url + "/v1/orchestrate"

    print("run_agent: resolving agent id for '%s' …" % AGENT_NAME)
    try:
        agent_id = _resolve_agent_id(base, token, AGENT_NAME)
    except SystemExit as exc:
        # Non-blocking: an Orchestrate outage must not block the PR.
        print("::warning title=QueryLens unavailable::%s" % exc)
        _write_skipped(args.output, str(exc))
        sys.exit(0)

    # Build the run message: pass the entire input as the user message content.
    # The supervisor agent parses it as JSON.
    message_content = json.dumps(input_data)

    run_body = {
        "agent_id": agent_id,
        "message": {"role": "user", "content": message_content},
    }

    print("run_agent: starting run (repo=%s, pr=%s) …"
          % (input_data.get("repo"), input_data.get("pr_number")))
    try:
        run_resp = _post(base + "/runs", token, run_body, timeout=60)
    except SystemExit as exc:
        print("::warning title=QueryLens unavailable::%s" % exc)
        _write_skipped(args.output, str(exc))
        sys.exit(0)

    run_id = run_resp.get("run_id")
    if not run_id:
        msg = "No run_id in response: " + json.dumps(run_resp)[:300]
        print("::warning title=QueryLens unavailable::%s" % msg)
        _write_skipped(args.output, msg)
        sys.exit(0)

    print("run_agent: run_id=%s; polling every %ds (timeout %ds) …"
          % (run_id, POLL_INTERVAL_SECONDS, args.poll_timeout))

    deadline = time.monotonic() + args.poll_timeout
    result = {}
    status = "unknown"

    while time.monotonic() < deadline:
        time.sleep(POLL_INTERVAL_SECONDS)
        # Proactively refresh the IAM token 2 minutes before it expires.
        if time.monotonic() > token_expires - 120:
            try:
                token, token_expires = _iam_token_with_expiry(api_key)
                print("run_agent: IAM token refreshed")
            except SystemExit as exc:
                print("::warning title=QueryLens poll error::token refresh failed: %s" % exc)
        try:
            result = _get(base + "/runs/" + run_id, token, timeout=30)
        except SystemExit as exc:
            # Transient errors during polling: warn, do not fail the job.
            print("::warning title=QueryLens poll error::%s" % exc)
            continue

        status = result.get("status", "unknown")
        print("run_agent: status=%s" % status)
        if status in TERMINAL_STATUSES:
            break
    else:
        status = "timeout"
        print("::warning title=QueryLens timeout::Run %s did not complete within %ds."
              % (run_id, args.poll_timeout))

    output = {
        "run_id": run_id,
        "status": status,
        "result": result,
        "repo": input_data.get("repo"),
        "pr_number": input_data.get("pr_number"),
    }
    with open(args.output, "w") as fh:
        json.dump(output, fh, indent=2)
    print("run_agent: wrote %s (status=%s)" % (args.output, status))


def _write_skipped(path: str, reason: str) -> None:
    with open(path, "w") as fh:
        json.dump({"status": "skipped", "reason": reason}, fh, indent=2)


if __name__ == "__main__":
    main()
