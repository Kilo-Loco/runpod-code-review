"""/approve and /changes from a maintainer.

  /approve          merge, but only the exact commit the latest review covered, and never while
                    that review found blockers. With majors, merging also opens a follow-up PR
                    that fixes them (or an issue, if Inkling can't).
  /changes <note>   request changes with the note; the author makes the fix.

The model never merges anything: a person's comment triggers the merge, and GitHub refuses it if a
commit was pushed after the review.
"""
import base64
import json
import re
import time
import urllib.error

import fix
import panel
from common import BOT, FIX_PR_MARKER, MAJORS_MARKER, REVIEW_MARKER, comment, env, gh, gh_paged, log, react

MERGE_METHOD = env("INKLING_MERGE_METHOD", "squash")
REVIEW_RE = re.compile(re.escape(REVIEW_MARKER) + r" sha=([0-9a-f]{40}) verdict=([A-Z_]+) -->")
MAJORS_RE = re.compile(re.escape(MAJORS_MARKER) + r"([A-Za-z0-9+/=]+) -->")


def latest_review(repo, number):
    """(sha, verdict, majors) from the newest review comment, trusting only the Actions bot."""
    found = (None, None, [])
    for c in gh_paged(f"/repos/{repo}/issues/{number}/comments"):
        if c["user"]["login"] != BOT:
            continue
        body = c.get("body") or ""
        m = REVIEW_RE.search(body)
        if m:
            majors = []
            mm = MAJORS_RE.search(body)
            if mm:
                try:
                    majors = json.loads(base64.b64decode(mm.group(1)))
                except ValueError:
                    majors = []
            found = (m.group(1), m.group(2), majors)
    return found


def changes(repo, number, comment_obj, note):
    react(repo, comment_obj["id"], "eyes")
    note = note or "Changes requested. See the review above."
    who = comment_obj["user"]["login"]
    try:
        gh(f"/repos/{repo}/pulls/{number}/reviews", method="POST",
           body={"event": "REQUEST_CHANGES", "body": f"Changes requested by @{who}:\n\n{note}"})
    except urllib.error.HTTPError as e:
        log(f"could not submit a review (HTTP {e.code}); commenting instead")
        comment(repo, number, f"**Changes requested** by @{who}:\n\n{note}")
    react(repo, comment_obj["id"], "+1")


def approve(repo, number, comment_obj, base_root):
    cid = comment_obj["id"]
    react(repo, cid, "eyes")
    pr = gh(f"/repos/{repo}/pulls/{number}")
    if pr["state"] != "open":
        comment(repo, number, "This PR isn't open, so there's nothing to merge.")
        return
    sha, verdict, majors = latest_review(repo, number)
    if not sha or verdict not in ("READY", "FOLLOWUP", "BLOCKED"):
        comment(repo, number, "There's no finished review of this PR yet, so I won't merge it. "
                              "Reply `/review`, wait for it, then `/approve`.")
        react(repo, cid, "confused")
        return
    if sha != pr["head"]["sha"]:
        comment(repo, number, f"Commits were pushed after the review (reviewed `{sha[:7]}`, now "
                              f"`{pr['head']['sha'][:7]}`), so I won't merge. Reply `/review`, then `/approve` again.")
        react(repo, cid, "confused")
        return
    if verdict == "BLOCKED":
        comment(repo, number, "🛑 The review found blockers, so `/approve` won't merge this. Reply `/fix` to have "
                              "Inkling fix them, or `/changes <note>` to ask the author. Then `/approve` the new review.")
        react(repo, cid, "confused")
        return

    # Fix PRs keep the contributor's commits: a merge commit keeps their authorship, and GitHub
    # marks their original PR as merged once its commits are in the base branch.
    is_fix_pr = panel.is_bot_fix_pr(pr) and FIX_PR_MARKER in (pr.get("body") or "")
    method = "merge" if is_fix_pr else MERGE_METHOD
    try:
        merged = gh(f"/repos/{repo}/pulls/{number}/merge", method="PUT", body={"sha": sha, "merge_method": method})
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        comment(repo, number, f"GitHub refused the merge (HTTP {e.code}): `{detail}`")
        react(repo, cid, "confused")
        raise SystemExit(1)
    react(repo, cid, "rocket")
    log(f"merged {repo}#{number} at {sha[:7]} ({method})")

    if is_fix_pr:
        m = re.search(re.escape(FIX_PR_MARKER) + r"(\d+) -->", pr.get("body") or "")
        original = int(m.group(1))
        comment(repo, original, f"Merged in #{number}, with your commits and a few fixes on top. "
                                "Thank you for the contribution!")
        time.sleep(5)
        if gh(f"/repos/{repo}/pulls/{original}")["state"] == "open":
            gh(f"/repos/{repo}/pulls/{original}", method="PATCH", body={"state": "closed"})
    if verdict == "FOLLOWUP" and majors:
        fix.open_followup(repo, pr, majors, merged["sha"], base_root)
