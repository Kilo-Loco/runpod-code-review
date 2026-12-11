"""Codebase context for the panel, read from a checkout of the base branch.

The base branch is the repo's own trusted code; the PR's code is never checked out. Nothing here
runs repository code either: it reads files and uses `git ls-files` / `git grep`.
"""
import os
import re
import subprocess
from collections import Counter

from common import MAX_FILE_CHARS, log, safe_path

CONFIG_FILE = ".github/runpod-code-review.yml"  # optional house rules, free-form
RULE_FILES = {
    "architecture.md", "contributing.md", "agents.md", "claude.md", "conventions.md", "style.md",
    "styleguide.md", "coding-guidelines.md", "coding_guidelines.md", "development.md", "security.md",
}
RULE_DIRS = ("", "docs", "doc", ".github")
MAX_RULES, MAX_DOC = 16_000, 6_000
MAX_MAP, MAX_RELATED = 6_000, 14_000
MAX_SYMBOLS = 15

DEF_RE = re.compile(
    r"\b(?:def|function|class|interface|type|enum|struct|func|fn|const|let|var|module)\s+([A-Za-z_$][\w$]{2,})")
MAKE_TARGET_RE = re.compile(r"^([A-Za-z0-9_.-]{3,}):(?!=)")
GENERIC = {"index", "main", "utils", "util", "readme", "init", "test", "tests", "types", "config", "makefile",
           "self", "this", "true", "false", "none", "null", "return", "default", "props", "data", "value"}


class Base:
    def __init__(self, root):
        self.root = os.path.realpath(root) if root and os.path.isdir(root) else None
        if not self.root:
            log("no base checkout: the panel gets the diff and API file reads only")

    # -- files ------------------------------------------------------------------------------

    def _full(self, path):
        full = os.path.realpath(os.path.join(self.root, safe_path(path)))
        if full != self.root and not full.startswith(self.root + os.sep):
            raise ValueError(f"path leaves the repo: {path!r}")
        return full

    def read(self, path, limit=MAX_FILE_CHARS):
        if not self.root:
            return "(no base checkout)"
        try:
            with open(self._full(path), encoding="utf-8", errors="replace") as f:
                text = f.read(limit + 1)
        except (OSError, ValueError) as e:
            return f"(could not read {path} on the base branch: {e.__class__.__name__})"
        return text if len(text) <= limit else text[:limit] + f"\n... (truncated at {limit} characters)"

    def list(self, path):
        if not self.root:
            return "(no base checkout)"
        try:
            full = self.root if path in ("", "/", ".") else self._full(path)
            names = sorted(os.listdir(full))
        except (OSError, ValueError) as e:
            return f"(could not list {path}: {e.__class__.__name__})"
        rel = os.path.relpath(full, self.root)
        out = []
        for n in names:
            if n == ".git":
                continue
            kind = "dir " if os.path.isdir(os.path.join(full, n)) else "file"
            out.append(f"{kind} {n if rel == '.' else rel + '/' + n}")
        return "\n".join(out) or "(empty)"

    def _git(self, *args):
        try:
            return subprocess.run(["git", "-C", self.root, *args], capture_output=True, text=True,
                                  timeout=30, errors="replace").stdout
        except (OSError, subprocess.TimeoutExpired):
            return ""

    def files(self):
        return [p for p in self._git("ls-files").splitlines() if p] if self.root else []

    def search(self, pattern, max_hits=30, exclude=()):
        """Fixed-string search of the base branch: path:line: text."""
        if not self.root:
            return "(no base checkout)"
        pattern = str(pattern or "")
        if len(pattern.strip()) < 3:
            return "(search for at least 3 characters)"
        out = self._git("grep", "-n", "-I", "-F", "--no-color", "-e", pattern, "--", ".")
        hits = [h for h in out.splitlines() if h.split(":", 1)[0] not in exclude]
        lines = [h if len(h) <= 220 else h[:220] + "…" for h in hits[:max_hits]]
        more = f"\n... {len(hits) - max_hits} more matches" if len(hits) > max_hits else ""
        return "\n".join(lines) + more if lines else f"(no matches for {pattern!r})"

    # -- context blocks ---------------------------------------------------------------------

    def rules(self):
        """The repo's own rules: architecture and contributing docs, agent instructions, house rules."""
        if not self.root:
            return "", []
        found = []
        for d in RULE_DIRS:
            folder = os.path.join(self.root, d)
            if not os.path.isdir(folder):
                continue
            for name in sorted(os.listdir(folder)):
                if name.lower() in RULE_FILES:
                    found.append(f"{d}/{name}" if d else name)
        if os.path.isfile(os.path.join(self.root, CONFIG_FILE)):
            found.insert(0, CONFIG_FILE)
        blocks, used = [], 0
        for path in found:
            text = self.read(path, MAX_DOC)
            if used + len(text) > MAX_RULES:
                break
            blocks.append(f'<doc path="{path}">\n{text}\n</doc>')
            used += len(text)
        return "\n".join(blocks), found[: len(blocks)]

    def repo_map(self, changed):
        files = self.files()
        if not files:
            return ""
        text = "\n".join(files)
        if len(text) <= MAX_MAP:
            return text
        # Too many files: folders with counts, plus everything next to the changed files.
        counts = Counter("/".join(p.split("/")[:2]) if "/" in p else "." for p in files)
        lines = [f"{d}/ ({n} files)" for d, n in sorted(counts.items())]
        dirs = {os.path.dirname(c) for c in changed}
        near = [p for p in files if os.path.dirname(p) in dirs]
        return "\n".join(lines)[: MAX_MAP // 2] + "\n\nNext to the changed files:\n" + "\n".join(near)[: MAX_MAP // 2]

    def related(self, files):
        """Where the code this PR touches is used elsewhere on the base branch."""
        if not self.root:
            return "", []
        changed = {f["filename"] for f in files}
        symbols = []
        for f in files:
            name = f["filename"]
            stem = os.path.splitext(os.path.basename(name))[0]
            if len(stem) >= 4 and stem.lower() not in GENERIC:
                symbols.append((stem, name))
            for raw in (f.get("patch") or "").splitlines():
                if not raw[:1] in "+-" or raw[:3] in ("+++", "---"):
                    continue
                line = raw[1:]
                for m in DEF_RE.finditer(line):
                    symbols.append((m.group(1), name))
                m = MAKE_TARGET_RE.match(line)
                if m and name.lower().endswith(("makefile", ".mk")):
                    symbols.append((m.group(1), name))
        seen, picked = set(), []
        for sym, src in symbols:
            if sym.lower() in GENERIC or sym.startswith(".") or sym in seen:
                continue
            seen.add(sym)
            picked.append((sym, src))
            if len(picked) >= MAX_SYMBOLS:
                break
        blocks, used = [], 0
        for sym, src in picked:
            out = self._git("grep", "-n", "-I", "-F", "-w", "--no-color", "-e", sym, "--", ".")
            hits = [h for h in out.splitlines() if h.split(":", 1)[0] not in changed]
            if not hits:
                continue
            by_file = {}
            for h in hits:
                path, line, _ = h.split(":", 2)
                by_file.setdefault(path, int(line))
            parts = [f"### `{sym}` (from {src}): used in {len(by_file)} other file(s)"]
            for path, line in list(by_file.items())[:3]:
                parts.append(f"{path}:{line}\n{self._snippet(path, line)}")
            block = "\n".join(parts)
            if used + len(block) > MAX_RELATED:
                break
            blocks.append(block)
            used += len(block)
        return "\n\n".join(blocks), [s for s, _ in picked]

    def _snippet(self, path, line, around=3):
        try:
            with open(self._full(path), encoding="utf-8", errors="replace") as f:
                lines = f.read(400_000).splitlines()
        except (OSError, ValueError):
            return ""
        lo, hi = max(0, line - 1 - around), min(len(lines), line + around)
        return "\n".join(f"{i + 1:>5}  {lines[i][:200]}" for i in range(lo, hi))
