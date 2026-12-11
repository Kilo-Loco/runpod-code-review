"""Deterministic checks. They don't depend on the model, so a PR can't talk its way past them.

Two kinds of result:
- hard blockers: always block the merge, whatever the panel says (leaked secrets).
- hints: risky patterns handed to the panel, which decides whether each is a real problem.
"""
import re

DOC_EXT = (".md", ".mdx", ".txt", ".rst", ".adoc")
SCRIPT_NAMES = {"makefile", "dockerfile", "justfile", "taskfile.yml", "procfile"}
SCRIPT_EXT = (".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd", ".mk")
DEP_FILES = {
    "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb",
    "requirements.txt", "pyproject.toml", "poetry.lock", "uv.lock", "pipfile.lock",
    "cargo.toml", "cargo.lock", "go.mod", "go.sum", "gemfile", "gemfile.lock",
}
SECRET_PATTERNS = [
    (r"AKIA[0-9A-Z]{16}", "AWS access key"),
    (r"gh[pousr]_[A-Za-z0-9]{36,}", "GitHub token"),
    (r"github_pat_[A-Za-z0-9_]{50,}", "GitHub token"),
    (r"hf_[A-Za-z0-9]{30,}", "Hugging Face token"),
    (r"sk-[A-Za-z0-9_-]{32,}", "API secret key"),
    (r"rpa_[A-Za-z0-9]{30,}", "Runpod API key"),
    (r"xox[abposr]-[A-Za-z0-9-]{20,}", "Slack token"),
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----", "private key"),
]
PIPE_TO_SHELL = re.compile(r"(curl|wget|iwr|Invoke-WebRequest)[^\n|]*\|\s*(sudo\s+)?(ba|z)?sh\b", re.I)
URL_RE = re.compile(r"https?://([A-Za-z0-9.-]+)")
# In a Makefile recipe, `$ans` is make's variable `a` followed by "ns": shell variables need `$$`.
MAKE_SINGLE_DOLLAR = re.compile(r"(?<!\$)\$([A-Za-z_][A-Za-z0-9_]+)")
MAKE_AUTOMATIC_IN_QUOTES = re.compile(r"\"\$[@<^*?]\"")


def added_lines(f):
    """(line number in the new file, text) for each added line of a file's patch."""
    out, line = [], 0
    for raw in (f.get("patch") or "").splitlines():
        if raw.startswith("@@"):
            m = re.search(r"\+(\d+)", raw)
            line = int(m.group(1)) - 1 if m else line
        elif raw.startswith("+") and not raw.startswith("+++"):
            line += 1
            out.append((line, raw[1:]))
        elif not raw.startswith("-"):
            line += 1
    return out


def is_makefile(path):
    name = path.rsplit("/", 1)[-1].lower()
    return name in ("makefile", "gnumakefile") or name.endswith(".mk")


def run(pr, files, commits):
    hard, hints = [], []  # (file, line, text)
    paths = [f["filename"] for f in files]
    title = (pr.get("title") or "").lower()

    workflow = [p for p in paths if p.startswith(".github/")]
    if workflow:
        hints.append((workflow[0], None, f"Changes GitHub config or workflows, which run with repo permissions: {', '.join(workflow)}"))
    scripts = [p for p in paths if p.rsplit("/", 1)[-1].lower() in SCRIPT_NAMES or p.lower().endswith(SCRIPT_EXT)]
    if scripts:
        hints.append((scripts[0], None, f"Adds or changes files that run commands: {', '.join(scripts)}"))
    deps = [p for p in paths if p.rsplit("/", 1)[-1].lower() in DEP_FILES]
    if deps:
        hints.append((deps[0], None, f"Changes dependencies or install scripts: {', '.join(deps)}"))
    looks_like_docs = title.startswith("docs") or "readme" in title or "documentation" in title
    non_doc = [p for p in paths if not p.lower().endswith(DOC_EXT) and "/docs/" not in f"/{p}"]
    if looks_like_docs and non_doc:
        hints.append((non_doc[0], None, f"Titled as a docs change but also changes non-doc files: {', '.join(non_doc)}"))

    domains = set()
    for f in files:
        name = f["filename"]
        for n, text in added_lines(f):
            if PIPE_TO_SHELL.search(text):
                hints.append((name, n, "Pipes a download straight into a shell"))
            for pattern, label in SECRET_PATTERNS:
                if re.search(pattern, text):
                    hard.append((name, n, f"Possible leaked secret ({label}). Remove it and rotate the credential: "
                                          "it stays in the git history even after a later commit deletes it."))
            domains.update(m.lower() for m in URL_RE.findall(text))
            if is_makefile(name) and text.startswith("\t"):
                for m in MAKE_SINGLE_DOLLAR.finditer(text):
                    hints.append((name, n, f"Makefile recipe uses `${m.group(1)}`: make reads it as `$({m.group(1)[0]})` "
                                           f"followed by `{m.group(1)[1:]}`. A shell variable needs `$${m.group(1)}`."))
                if MAKE_AUTOMATIC_IN_QUOTES.search(text):
                    hints.append((name, n, "Makefile recipe quotes a make automatic variable such as \"$@\" (the target "
                                           "name). If the shell's \"$@\" was meant, it needs \"$$@\"."))
        if f.get("status") in ("added", "modified") and not f.get("patch") and f.get("changes", 0) == 0:
            hints.append((name, None, "Binary or unreviewable file"))
    domains -= {"localhost", "127.0.0.1", "github.com", "docs.github.com"}
    if domains:
        hints.append((None, None, f"Adds links to: {', '.join(sorted(domains))}"))

    author = pr["user"]["login"]
    others = sorted({(c.get("author") or {}).get("login") for c in commits} - {author, None})
    if others:
        hints.append((None, None, f"Includes commits by other accounts: {', '.join(others)}"))
    return hard, hints
