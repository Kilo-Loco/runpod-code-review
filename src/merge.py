"""Merge conflicts: bring the base branch into a PR branch, leaving only real conflicts to the model.

No checkout of PR code and nothing is run. Files changed on both sides are merged with
`git merge-file` (text only); files changed only on the base side are copied by blob id. The result
is a normal merge commit (two parents), so the contributor's history is kept.
"""
import os
import subprocess
import tempfile
import time
import urllib.error

from common import get_file, gh, gh_paged, log

MAX_BOTH_SIDES = 12      # files changed on both sides
MAX_CONFLICTED = 6       # of those, files with conflict markers
MAX_FILE_CHARS = 150_000


class Refuse(Exception):
    """A conflict this action won't resolve; the message says why, for the maintainer."""


def fresh(repo, number):
    """The PR, once GitHub has computed mergeable_state (it starts out null)."""
    pr = gh(f"/repos/{repo}/pulls/{number}")
    for _ in range(4):
        if pr.get("mergeable") is not None:
            break
        time.sleep(2)
        pr = gh(f"/repos/{repo}/pulls/{number}")
    return pr


def conflicting(pr):
    return pr.get("mergeable_state") == "dirty"


def has_markers(text):
    return any(line.startswith(("<<<<<<< ", ">>>>>>> ")) for line in text.splitlines())


def _read(repo, path, ref):
    try:
        text = get_file(repo, path, ref)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return ""
        raise
    if "\x00" in text or len(text) > MAX_FILE_CHARS:
        raise Refuse(f"`{path}` is binary or too large to merge here")
    return text


def merge_file(ours, base, theirs, base_ref):
    """(text, conflict_count) from git's three-way merge of three strings."""
    with tempfile.TemporaryDirectory() as d:
        paths = []
        for name, text in (("ours", ours), ("base", base), ("theirs", theirs)):
            p = os.path.join(d, name)
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            paths.append(p)
        r = subprocess.run(["git", "merge-file", "-p", "-L", "this branch", "-L", "merge base", "-L", base_ref, *paths],
                           capture_output=True, text=True)
        if r.returncode < 0 or r.returncode > 127:
            raise Refuse("git could not merge a file")
        return r.stdout, r.returncode


def prepare(repo, pr, head_repo):
    """Plan the merge of pr's base branch into its head.

    Returns {base_sha, texts: {path: (head_text, merged_text)}, conflicted: [paths], base_only: [tree entries]}.
    Raises Refuse for anything too big, binary, renamed or deleted on both sides.
    """
    base_ref, head_sha = pr["base"]["ref"], pr["head"]["sha"]
    base_sha = gh(f"/repos/{repo}/git/ref/heads/{base_ref}")["object"]["sha"]
    try:
        cmp = gh(f"/repos/{repo}/compare/{head_sha}...{base_sha}")
    except urllib.error.HTTPError as e:
        raise Refuse(f"GitHub couldn't compare the branches (HTTP {e.code})")
    base_files = cmp.get("files") or []
    if len(base_files) >= 300:
        raise Refuse(f"`{base_ref}` has too many changes since this branch started")
    merge_base = cmp["merge_base_commit"]["sha"]
    head_files = {f["filename"]: f for f in gh_paged(f"/repos/{repo}/pulls/{pr['number']}/files")}
    both = [f for f in base_files if f["filename"] in head_files]
    if len(both) > MAX_BOTH_SIDES:
        raise Refuse(f"{len(both)} files changed on both sides; that's more than I'll merge automatically")
    tree = {e["path"]: e for e in gh(f"/repos/{repo}/git/trees/{base_sha}?recursive=1").get("tree", [])}

    texts, conflicted, base_only = {}, [], []
    for f in base_files:
        path, status = f["filename"], f["status"]
        if status == "renamed":
            raise Refuse(f"`{f.get('previous_filename')}` was renamed on `{base_ref}`")
        if path in head_files:
            if status == "removed" or head_files[path]["status"] == "removed":
                raise Refuse(f"`{path}` was deleted on one side and changed on the other")
            ours = _read(head_repo, path, head_sha)
            merged, n = merge_file(ours, _read(repo, path, merge_base), _read(repo, path, base_sha), base_ref)
            texts[path] = (ours, merged)
            if n:
                conflicted.append(path)
        elif status == "removed":
            base_only.append({"path": path, "mode": "100644", "type": "blob", "sha": None})
        else:
            entry = tree.get(path)
            if not entry or entry["type"] != "blob":
                raise Refuse(f"couldn't read `{path}` from `{base_ref}`")
            base_only.append({"path": path, "mode": entry["mode"], "type": "blob", "sha": entry["sha"]})
    if len(conflicted) > MAX_CONFLICTED:
        raise Refuse(f"{len(conflicted)} files conflict; that's more than I'll resolve automatically")
    log(f"merge plan: {len(base_only)} base-only, {len(texts)} both sides, {len(conflicted)} conflicted")
    return {"base_sha": base_sha, "texts": texts, "conflicted": conflicted, "base_only": base_only}
