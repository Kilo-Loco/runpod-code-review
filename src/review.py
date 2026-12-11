"""Review one pull request with the panel and post (then update) one review comment."""
import base64
import json
import time

import checks
import panel
from common import (COLD_START_NOTE, DRY_RUN, MAJORS_MARKER, REVIEW_MARKER, Status, badges, clean,
                    endpoint_info, gh, gh_paged, log, react)
from context import Base

TITLE = "Runpod code review"
HEAD = {
    "READY": "✅ Ready to merge",
    "FOLLOWUP": "🟠 Mergeable with a follow-up",
    "BLOCKED": "🛑 Blocked",
}


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def render_status(pr, info=None, failed=None):
    sha = pr["head"]["sha"][:7]
    if failed:
        head = f"### {TITLE}: ❌ Couldn't finish reviewing `{sha}`"
        note = f"{clean(failed, 300)}\n\nReply **`/review`** to try again."
    else:
        head = f"### {TITLE}: ⏳ Reviewing `{sha}`…"
        note = ("The panel (security, correctness, codebase fit) is reading the change and the code around it."
                if info else COLD_START_NOTE) + " This comment turns into the review when it's done."
    # No sha= here, so /approve can't merge until a finished review names the commit.
    return f"{head}\n\n{badges(info)}\n\n{note}\n\n{REVIEW_MARKER} status={'failed' if failed else 'pending'} -->"


def finding_lines(items):
    out = []
    for i, k in enumerate(items, 1):
        where = f"`{clean(k.get('file'), 120)}{':' + str(k['line']) if k.get('line') else ''}`"
        out += [f"{i}. **{clean(k.get('title'), 120)}** · {where}",
                f"   {clean(k.get('why'), 500)}",
                f"   *Fix:* {clean(k.get('fix'), 300)}"]
    return out


def render(pr, result, ctx, info, seconds):
    sha, verdict = pr["head"]["sha"], result["verdict"]
    blockers, majors = result["blockers"], result["majors"]
    counts = ", ".join(x for x in (plural(len(blockers), "blocker") if blockers else "",
                                   plural(len(majors), "major") if majors else "") if x)
    lines = [f"### {TITLE}: {HEAD[verdict]}{': ' + counts if counts else ''}", "",
             badges(info, seconds), ""]
    if result.get("summary"):
        lines += [f"**What it does:** {clean(result['summary'])}", ""]
    if blockers:
        lines += ["**🛑 Blockers**: must be fixed before this can merge", *finding_lines(blockers), ""]
    if majors:
        lines += ["**🟠 Majors**: fine to merge if a follow-up PR fixes them right away", *finding_lines(majors), ""]
    if not blockers and not majors:
        lines += ["No blockers or majors found.", ""]

    s = result["stats"]
    judged_out = max(0, s["proposed"] - s["unverified"] - len(blockers) - len(majors))
    read = ", ".join(f"`{n}`" for n in ctx["rule_names"]) or "no rule docs found"
    used = ", ".join(f"`{clean(n, 40)}`" for n in ctx["symbols"][:8]) or "none"
    lines += [
        "<details><summary>How this was reviewed</summary>", "",
        f"- **Panel:** security, correctness and codebase-fit reviewers, then a judge. {plural(s['lookups'], 'file lookup')}.",
        f"- **Codebase context:** {read}; usages of {used}.",
        f"- **Findings:** {s['proposed']} proposed, {s['unverified']} dropped because the quoted line isn't in the PR, "
        f"{judged_out} dropped or merged by the judge.",
        f"- **Commit:** `{sha[:7]}`. A triage aid, not a security guarantee.",
        "", "</details>", "",
    ]
    if verdict == "READY":
        lines.append("Maintainer: reply **`/approve`** to merge this exact commit.")
    elif verdict == "FOLLOWUP":
        lines.append("Maintainer: reply **`/approve`** to merge this commit and open a follow-up PR that fixes the "
                     "majors, or **`/fix`** to fix them here first.")
    else:
        lines.append("Maintainer: **`/approve` won't merge while there are blockers.** Reply **`/fix`** to have "
                     "Inkling fix them, or **`/changes <note>`** to ask the author.")
    lines += ["", f"{REVIEW_MARKER} sha={sha} verdict={verdict} -->"]
    if majors:
        packed = base64.b64encode(json.dumps(majors).encode()).decode()
        lines.append(f"{MAJORS_MARKER}{packed} -->")
    return "\n".join(lines)


def run(repo, number, comment_id="", base_root=None):
    """Review a PR. fix.py and commands.py call this for PRs this action opens or pushes to."""
    react(repo, comment_id, "eyes")
    pr = gh(f"/repos/{repo}/pulls/{number}")
    if pr["state"] != "open" and not DRY_RUN:
        log("PR is not open; nothing to review")
        return None
    files = gh_paged(f"/repos/{repo}/pulls/{number}/files")
    commits = gh_paged(f"/repos/{repo}/pulls/{number}/commits")
    hard, hints = checks.run(pr, files, commits)
    log(f"reviewing {repo}#{number} at {pr['head']['sha'][:7]}: {len(files)} files, "
        f"{len(hard)} hard blocker(s), {len(hints)} hint(s)")

    status = Status(repo, number, REVIEW_MARKER)
    status.set(render_status(pr))
    info = {}

    def ready():
        info.update(endpoint_info())
        status.set(render_status(pr, info))

    start = time.time()
    try:
        ctx = panel.build_context(pr, files, commits, Base(base_root), hard, hints)
        log(f"context: rules={ctx['rule_names']} symbols={ctx['symbols']} prompt={len(ctx['prompt'])} chars")
        result = panel.review(ctx, on_ready=ready)
    except BaseException as e:  # includes sys.exit from the endpoint retry loop
        try:
            status.set(render_status(pr, info, failed=f"The review stopped: {str(e) or type(e).__name__}"))
        finally:
            react(repo, comment_id, "confused")
        raise
    seconds = time.time() - start
    log(f"verdict {result['verdict']} in {seconds:.0f}s: {len(result['blockers'])} blocker(s), "
        f"{len(result['majors'])} major(s), stats {result['stats']}")
    status.set(render(pr, result, ctx, info, seconds))
    react(repo, comment_id, "+1")
    return result
