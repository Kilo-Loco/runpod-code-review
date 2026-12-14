"""Where the bot's output goes. The timeline only grows:

  check run         progress ("reviewing..."), then the verdict as pass/neutral/fail on the commit
  PR review         one per reviewed commit: verdict, what changed since the last review, findings,
                    and inline comments on the lines they point at
  command replies   a short comment quoting the command; edited only while its own task runs

Nothing here edits an earlier review. A new review dismisses the old "changes requested" one and
resolves the inline threads whose finding is fixed.
"""
import base64
import json
import re
import urllib.error

from common import BOT, DRY_RUN, FINDINGS_MARKER, GH_API, REVIEW_MARKER, MAJORS_MARKER, gh, gh_paged, has, log, marker_re

CHECK_NAME = "Runpod code review"
FINDING_MARKER = "<!-- rcr-finding"
REVIEW_RE = re.compile(marker_re(REVIEW_MARKER) + r" sha=([0-9a-f]{40}) verdict=([A-Z_]+) -->")
FINDINGS_RE = re.compile(marker_re(FINDINGS_MARKER) + r"([A-Za-z0-9+/=]+) -->")
MAJORS_RE = re.compile(marker_re(MAJORS_MARKER) + r"([A-Za-z0-9+/=]+) -->")
CONCLUSION = {"READY": "success", "FOLLOWUP": "neutral", "BLOCKED": "failure"}


# --------------------------------------------------------------------------- check runs


def start_check(repo, sha, summary):
    """An in-progress check on the commit. Returns its id, or None (no checks:write, dry run)."""
    if DRY_RUN:
        log(f"[check] in progress: {summary}")
        return None
    try:
        return gh(f"/repos/{repo}/check-runs", method="POST", body={
            "name": CHECK_NAME, "head_sha": sha, "status": "in_progress",
            "output": {"title": "Reviewing…", "summary": summary}})["id"]
    except urllib.error.HTTPError as e:
        log(f"no check run (HTTP {e.code}); add `checks: write` to the workflow permissions")
        return None


def update_check(repo, check_id, summary, title=None, conclusion=None):
    if DRY_RUN:
        log(f"[check] {conclusion or 'update'}: {title or ''} {summary}")
        return
    if not check_id:
        return
    body = {"output": {"title": title or "Reviewing…", "summary": summary}}
    if conclusion:
        body.update(status="completed", conclusion=conclusion)
    try:
        gh(f"/repos/{repo}/check-runs/{check_id}", method="PATCH", body=body)
    except urllib.error.HTTPError as e:
        log(f"could not update the check run: HTTP {e.code}")


# --------------------------------------------------------------------------- previous review


def _decode(rx, body):
    m = rx.search(body or "")
    if not m:
        return None
    try:
        return json.loads(base64.b64decode(m.group(1)))
    except ValueError:
        return None


def latest_review(repo, number):
    """(sha, verdict, findings) of the newest finished bot review: a PR review or an old-style comment."""
    items = []
    for r in gh_paged(f"/repos/{repo}/pulls/{number}/reviews"):
        if (r.get("user") or {}).get("login") == BOT:
            items.append((r.get("submitted_at") or "", r.get("body") or ""))
    for c in gh_paged(f"/repos/{repo}/issues/{number}/comments"):
        if c["user"]["login"] == BOT:
            items.append((c["created_at"], c.get("body") or ""))
    items.sort(key=lambda i: i[0])
    found = (None, None, [])
    for _, body in items:
        m = REVIEW_RE.search(body)
        if not m:
            continue
        findings = _decode(FINDINGS_RE, body)
        if findings is None:  # older comments carried only the majors
            findings = [{**k, "severity": "MAJOR"} for k in (_decode(MAJORS_RE, body) or [])]
        found = (m.group(1), m.group(2), findings)
    return found


# --------------------------------------------------------------------------- inline comments


def right_lines(patch):
    """Line numbers on the new side of a unified diff that GitHub accepts an inline comment on."""
    lines, new = set(), 0
    for row in (patch or "").splitlines():
        m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", row)
        if m:
            new = int(m.group(1))
        elif row.startswith("-") or row.startswith("\\"):
            continue
        elif row.startswith("+") or row.startswith(" "):
            lines.add(new)
            new += 1
    return lines


def inline_comments(findings, files, sha):
    allowed = {f["filename"]: right_lines(f.get("patch")) for f in files}
    out = []
    for n, k in enumerate(findings, 1):
        path, line = k.get("file"), k.get("line")
        try:
            line = int(line)
        except (TypeError, ValueError):
            continue
        if line not in allowed.get(path, ()):
            continue
        icon = "🛑" if k["severity"] == "BLOCKER" else "🟠"
        from common import clean  # local: keeps the import list short
        body = (f"{icon} **{k['severity'].title()}: {clean(k.get('title'), 120)}**\n\n{clean(k.get('why'), 500)}\n\n"
                f"*Fix:* {clean(k.get('fix'), 300)}\n\n{FINDING_MARKER} n={n} sha={sha[:7]} -->")
        out.append({"path": path, "line": line, "side": "RIGHT", "body": body})
    return out


# --------------------------------------------------------------------------- the review itself


def dismiss_old(repo, number, keep_id=None):
    """Dismiss the bot's earlier 'changes requested' reviews, so only the newest verdict blocks."""
    if DRY_RUN:
        return
    for r in gh_paged(f"/repos/{repo}/pulls/{number}/reviews"):
        if (r.get("user") or {}).get("login") == BOT and r["state"] == "CHANGES_REQUESTED" and r["id"] != keep_id:
            try:
                gh(f"/repos/{repo}/pulls/{number}/reviews/{r['id']}/dismissals", method="PUT",
                   body={"message": "Superseded by a newer review of a newer commit."})
            except urllib.error.HTTPError as e:
                log(f"could not dismiss review {r['id']}: HTTP {e.code}")


def resolve_threads(repo, number, prev_sha, resolved):
    """Resolve the bot's inline threads for findings the judge says are fixed. Best effort."""
    wanted = {f"n={n} sha={prev_sha[:7]}" for n in resolved}
    if DRY_RUN or not wanted:
        return
    owner, name = repo.split("/")
    q = ("query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){pullRequest(number:$n){"
         "reviewThreads(first:100){nodes{id isResolved comments(first:1){nodes{body}}}}}}}")
    try:
        data = gh(f"{GH_API}/graphql", method="POST", body={"query": q, "variables": {"o": owner, "r": name, "n": number}})
        for t in data["data"]["repository"]["pullRequest"]["reviewThreads"]["nodes"]:
            body = (t["comments"]["nodes"] or [{}])[0].get("body") or ""
            if not t["isResolved"] and has(FINDING_MARKER, body) and any(w in body for w in wanted):
                gh(f"{GH_API}/graphql", method="POST", body={
                    "query": "mutation($id:ID!){resolveReviewThread(input:{threadId:$id}){thread{id}}}",
                    "variables": {"id": t["id"]}})
    except (urllib.error.HTTPError, KeyError, TypeError) as e:
        log(f"could not resolve threads: {e}")


def post_review(repo, number, sha, body, verdict, findings, files):
    """Submit the review for one commit. BLOCKED requests changes; everything else is a plain comment.

    Falls back step by step (no inline comments, then a plain comment) so a verdict is always posted.
    Returns the review id, or None in a dry run.
    """
    comments = inline_comments(findings, files, sha)
    if DRY_RUN:
        log(f"\n----- review on #{number} (dry run, {verdict}, {len(comments)} inline) -----\n{body}\n")
        for c in comments:
            log(f"  inline {c['path']}:{c['line']}: {c['body'].splitlines()[0]}")
        return None
    events = ["REQUEST_CHANGES", "COMMENT"] if verdict == "BLOCKED" else ["COMMENT"]
    for event in events:
        for with_inline in ([True, False] if comments else [False]):
            payload = {"commit_id": sha, "body": body, "event": event}
            if with_inline:
                payload["comments"] = comments
            try:
                rid = gh(f"/repos/{repo}/pulls/{number}/reviews", method="POST", body=payload)["id"]
                dismiss_old(repo, number, keep_id=rid)
                return rid
            except urllib.error.HTTPError as e:
                log(f"review POST failed ({event}, inline={with_inline}): HTTP {e.code}")
    # Last resort: an ordinary comment still carries the markers /approve reads.
    gh(f"/repos/{repo}/issues/{number}/comments", method="POST", body={"body": body})
    return None
