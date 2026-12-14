"""Review one pull request with the panel: a check run for progress, a new PR review for the verdict."""
import base64
import json
import time

import checks
import merge
import panel
import publish
from common import (COLD_START_NOTE, DRY_RUN, FINDINGS_MARKER, MAJORS_MARKER, REVIEW_MARKER, badges, clean,
                    comment, endpoint_info, gh, gh_paged, log, react)
from context import Base

TITLE = "Runpod code review"
HEAD = {
    "READY": "✅ Ready to merge",
    "FOLLOWUP": "🟠 Mergeable with a follow-up",
    "BLOCKED": "🛑 Blocked",
}


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def finding_lines(items):
    out = []
    for i, k in enumerate(items, 1):
        where = f"`{clean(k.get('file'), 120)}{':' + str(k['line']) if k.get('line') else ''}`"
        out += [f"{i}. **{clean(k.get('title'), 120)}** · {where}",
                f"   {clean(k.get('why'), 500)}",
                f"   *Fix:* {clean(k.get('fix'), 300)}"]
    return out


def render(pr, result, ctx, info, seconds, previous=None, prev_sha=None):
    sha, verdict = pr["head"]["sha"], result["verdict"]
    blockers, majors = result["blockers"], result["majors"]
    counts = ", ".join(x for x in (plural(len(blockers), "blocker") if blockers else "",
                                   plural(len(majors), "major") if majors else "") if x)
    lines = [f"### {TITLE}: {HEAD[verdict]}{': ' + counts if counts else ''}", "",
             badges(info, seconds), ""]
    if result.get("summary"):
        lines += [f"**What it does:** {clean(result['summary'])}", ""]
    if previous:
        gone, open_ = result.get("resolved") or [], result.get("still_open") or []
        title = lambda n: clean(previous[n - 1].get("title"), 100)
        rows = [f"- ✔ Resolved: {title(n)}" for n in gone if 1 <= n <= len(previous)]
        rows += [f"- ✖ Still open: {title(n)}" for n in open_ if 1 <= n <= len(previous)]
        if rows:
            lines += [f"**Since `{prev_sha[:7]}`:**", *rows, ""]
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
                     "the bot fix them, or **`/changes <note>`** to ask the author.")
    if merge.conflicting(pr):
        lines += ["", f"⚠️ **This PR has merge conflicts with `{pr['base']['ref']}`.** Reply **`/fix`** and the bot will "
                      "merge the branch in and resolve them, then check the result."]
    lines += ["", f"{REVIEW_MARKER} sha={sha} verdict={verdict} -->"]
    packed = base64.b64encode(json.dumps(blockers + majors).encode()).decode()
    lines.append(f"{FINDINGS_MARKER}{packed} -->")
    return "\n".join(lines)


def evaluate(repo, pr, files, commits, base_root, previous, on_ready=None):
    """Run the panel on a PR object. Shared by /review and by the bot checking its own code."""
    hard, hints = checks.run(pr, files, commits)
    ctx = panel.build_context(pr, files, commits, Base(base_root), hard, hints)
    log(f"context: rules={ctx['rule_names']} symbols={ctx['symbols']} prompt={len(ctx['prompt'])} chars")
    return panel.review(ctx, on_ready=on_ready, previous=previous), ctx


def summary_line(result):
    b, m = len(result["blockers"]), len(result["majors"])
    return HEAD[result["verdict"]] + (f": {plural(b, 'blocker')}, {plural(m, 'major')}" if b or m else "")


def publish_result(repo, number, pr, files, result, ctx, info, seconds, previous, prev_sha, check_id):
    sha = pr["head"]["sha"]
    body = render(pr, result, ctx, info, seconds, previous, prev_sha)
    publish.post_review(repo, number, sha, body, result["verdict"], result["blockers"] + result["majors"], files)
    if previous and prev_sha:
        publish.resolve_threads(repo, number, prev_sha, result.get("resolved") or [])
    publish.update_check(repo, check_id, summary_line(result), title=HEAD[result["verdict"]],
                         conclusion=publish.CONCLUSION[result["verdict"]])


def run(repo, number, comment_id="", base_root=None):
    """Review a PR. fix.py and commands.py call this for PRs this action opens or pushes to."""
    react(repo, comment_id, "eyes")
    pr = merge.fresh(repo, number)
    if pr["state"] != "open" and not DRY_RUN:
        log("PR is not open; nothing to review")
        return None
    files = gh_paged(f"/repos/{repo}/pulls/{number}/files")
    commits = gh_paged(f"/repos/{repo}/pulls/{number}/commits")
    prev_sha, _, previous = publish.latest_review(repo, number) if not DRY_RUN else (None, None, [])
    if prev_sha == pr["head"]["sha"]:
        previous, prev_sha = [], None  # same commit again: a fresh look, nothing "since"
    log(f"reviewing {repo}#{number} at {pr['head']['sha'][:7]}: {len(files)} files, previous review {prev_sha}")

    check_id = publish.start_check(repo, pr["head"]["sha"], COLD_START_NOTE)
    info = {}

    def ready():
        info.update(endpoint_info())
        publish.update_check(repo, check_id, "The panel (security, correctness, codebase fit) is reading the change "
                                              "and the code around it.")

    start = time.time()
    try:
        result, ctx = evaluate(repo, pr, files, commits, base_root, previous or None, ready)
    except BaseException as e:  # includes sys.exit from the endpoint retry loop
        reason = clean(str(e) or type(e).__name__, 300)
        publish.update_check(repo, check_id, f"The review stopped: {reason}", title="Couldn't finish",
                             conclusion="cancelled")
        if comment_id:  # someone asked for this review, so tell them; automatic runs just show the check
            comment(repo, number, f"> /review\n\n❌ Couldn't finish reviewing `{pr['head']['sha'][:7]}`: {reason}\n\n"
                                  "Reply **`/review`** to try again.")
        react(repo, comment_id, "confused")
        raise
    seconds = time.time() - start
    log(f"verdict {result['verdict']} in {seconds:.0f}s: {len(result['blockers'])} blocker(s), "
        f"{len(result['majors'])} major(s), stats {result['stats']}")
    publish_result(repo, number, pr, files, result, ctx, info, seconds, previous, prev_sha, check_id)
    react(repo, comment_id, "+1")
    return result
