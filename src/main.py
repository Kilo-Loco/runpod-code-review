#!/usr/bin/env python3
"""Entry point: works out from the GitHub event what to do.

  pull_request_target (opened, synchronize, reopened, ready_for_review)   review
  workflow_dispatch with a PR number                                       review
  issue_comment on a PR from an allowed account: /review /approve /changes /fix

Local test, posting nothing and pushing nothing (needs RUNPOD_API_KEY, INKLING_ENDPOINT_ID and a
GITHUB_TOKEN that can read the repo):
  python3 src/main.py --dry-run review --repo OWNER/REPO --pr 49 --base path/to/checkout
  python3 src/main.py --dry-run fix --repo OWNER/REPO --pr 49 --request "fix the Makefile issue" --base ...
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import commands  # noqa: E402
import fix  # noqa: E402
import review  # noqa: E402
from common import BOT, DRY_RUN, env, log  # noqa: E402

ALLOWED = fix.ALLOWED
COMMAND_RE = re.compile(r"^/(review|approve|changes|fix)\b[ \t]*(.*)", re.S | re.I)


def arg(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def dry_run():
    action = next(a for a in sys.argv[1:] if not a.startswith("--") and sys.argv[sys.argv.index(a) - 1] == "--dry-run")
    repo, number, base = arg("--repo"), int(arg("--pr")), arg("--base")
    if action == "review":
        review.run(repo, number, base_root=base)
    elif action == "fix":
        fix.run_fix(repo, number, {"id": 0, "user": {"login": "dry-run"}}, arg("--request", ""), base)
    else:
        sys.exit(f"unknown dry-run action {action}")


def main():
    if DRY_RUN:
        return dry_run()
    event_name = env("GITHUB_EVENT_NAME")
    with open(env("GITHUB_EVENT_PATH")) as f:
        event = json.load(f)
    repo = env("GITHUB_REPOSITORY")
    base = env("INKLING_BASE_DIR")
    enabled = {c.strip().lower() for c in env("INKLING_COMMANDS", "review,approve,changes,fix").split(",")}

    if event_name in ("pull_request_target", "pull_request"):
        pr = event["pull_request"]
        if "review" not in enabled or pr.get("draft"):
            log("skipping: draft PR or reviews not enabled for this step")
            return
        review.run(repo, pr["number"], base_root=base)
        return

    if event_name == "workflow_dispatch":
        number = env("INKLING_PR_NUMBER") or (event.get("inputs") or {}).get("pr_number")
        if not number:
            sys.exit("workflow_dispatch needs a PR number: set the action's pr-number input")
        review.run(repo, int(number), base_root=base)
        return

    if event_name != "issue_comment" or event.get("action") != "created":
        log(f"nothing to do for {event_name}")
        return
    issue, comment = event["issue"], event["comment"]
    if "pull_request" not in issue or comment["user"]["login"] == BOT:
        return
    m = COMMAND_RE.match((comment.get("body") or "").strip())
    if not m:
        return
    command, rest = m.group(1).lower(), m.group(2).strip()
    if command not in enabled:
        log(f"/{command} is handled by another step")
        return
    if (comment.get("author_association") or "").upper() not in ALLOWED:
        log(f"ignoring /{command} from {comment['user']['login']} ({comment.get('author_association')})")
        return
    number = issue["number"]
    if command == "review":
        review.run(repo, number, comment["id"], base_root=base)
    elif command == "approve":
        commands.approve(repo, number, comment, base)
    elif command == "changes":
        commands.changes(repo, number, comment, rest)
    elif command == "fix":
        fix.run_fix(repo, number, comment, rest, base)


if __name__ == "__main__":
    main()
