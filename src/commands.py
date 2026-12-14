"""/approve and /changes from a maintainer.

  /approve          merge, but only the exact commit the latest review covered, and never while
                    that review found blockers. With majors, merging also opens a follow-up PR
                    that fixes them (or an issue, if it can't).
  /changes <note>   request changes with the note; the author makes the fix.

The model never merges anything: a person's comment triggers the merge, and GitHub refuses it if a
commit was pushed after the review.
"""
import re
import time
import urllib.error

import fix
import merge
import panel
from common import FIX_PR_MARKER, Status, clean, comment, env, gh, has, log, marker_re, react
from publish import latest_review

MERGE_METHOD = env("RCR_MERGE_METHOD", "squash")


def reply(repo, number, comment_obj, text):
    """A reply to a command: it starts with the command it answers, so the timeline reads as a conversation."""
    cmd = clean(comment_obj.get("body") or "", 200)
    comment(repo, number, f"> {cmd}\n\n{text}")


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
    pr = merge.fresh(repo, number)
    if pr["state"] != "open":
        reply(repo, number, comment_obj, "This PR isn't open, so there's nothing to merge.")
        return
    sha, verdict, majors = latest_review(repo, number)
    if not sha or verdict not in ("READY", "FOLLOWUP", "BLOCKED"):
        reply(repo, number, comment_obj, "There's no finished review of this PR yet, so I won't merge it. "
                              "Reply `/review`, wait for it, then `/approve`.")
        react(repo, cid, "confused")
        return
    if sha != pr["head"]["sha"]:
        reply(repo, number, comment_obj, f"Commits were pushed after the review (reviewed `{sha[:7]}`, now "
                              f"`{pr['head']['sha'][:7]}`), so I won't merge. Reply `/review`, then `/approve` again.")
        react(repo, cid, "confused")
        return
    if merge.conflicting(pr):
        reply(repo, number, comment_obj, f"This PR has merge conflicts with `{pr['base']['ref']}`, so it can't merge. "
                                         "Reply `/fix` to have the bot resolve them, then `/approve` the new review.")
        react(repo, cid, "confused")
        return
    if verdict == "BLOCKED":
        reply(repo, number, comment_obj, "🛑 The review found blockers, so `/approve` won't merge this. Reply `/fix` to have "
                              "the bot fix them, or `/changes <note>` to ask the author. Then `/approve` the new review.")
        react(repo, cid, "confused")
        return

    # Fix PRs keep the contributor's commits: a merge commit keeps their authorship, and GitHub
    # marks their original PR as merged once its commits are in the base branch.
    is_fix_pr = panel.is_bot_fix_pr(pr) and has(FIX_PR_MARKER, pr.get("body"))
    method = "merge" if is_fix_pr else MERGE_METHOD
    try:
        merged = gh(f"/repos/{repo}/pulls/{number}/merge", method="PUT", body={"sha": sha, "merge_method": method})
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        reply(repo, number, comment_obj, f"GitHub refused the merge (HTTP {e.code}): `{detail}`")
        react(repo, cid, "confused")
        raise SystemExit(1)
    react(repo, cid, "rocket")
    log(f"merged {repo}#{number} at {sha[:7]} ({method})")

    if is_fix_pr:
        m = re.search(marker_re(FIX_PR_MARKER) + r"(\d+) -->", pr.get("body") or "")
        original = int(m.group(1))
        comment(repo, original, f"Merged in #{number}, with your commits and a few fixes on top. "
                                "Thank you for the contribution!")
        time.sleep(5)
        if gh(f"/repos/{repo}/pulls/{original}")["state"] == "open":
            gh(f"/repos/{repo}/pulls/{original}", method="PATCH", body={"state": "closed"})
    majors = [k for k in majors if k.get("severity") == "MAJOR"]
    if verdict == "FOLLOWUP" and majors:
        # One reply that starts as "fixing…" and becomes the link to the follow-up PR.
        status = Status(repo, number)
        cmd = clean(comment_obj.get("body") or "", 200)
        status.prefix = f"> {cmd}\n\n"
        fix.open_followup(repo, pr, majors, merged["sha"], base_root, status)
