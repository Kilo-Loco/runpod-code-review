"""Shared helpers: the GitHub API, the model endpoint on Runpod, and comment formatting.

Standard library only, so the action installs nothing on the runner.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

GH_API = os.environ.get("GITHUB_API_URL") or "https://api.github.com"
BOT = "github-actions[bot]"
BOT_AUTHOR = {"name": "github-actions[bot]", "email": "41898282+github-actions[bot]@users.noreply.github.com"}

# Hidden markers the bot puts in its own comments. Earlier versions wrote "inkling-..." instead of
# "rcr-..."; variants() lets every lookup still find comments made by those.
REVIEW_MARKER = "<!-- rcr-review"           # the review comment; sha= and verdict= follow
MAJORS_MARKER = "<!-- rcr-majors "          # base64 JSON of the majors (old format, still read)
FINDINGS_MARKER = "<!-- rcr-findings "      # base64 JSON of every kept finding, for the next review
FIX_MARKER = "<!-- rcr-fix"                 # a /fix status comment
FIX_PR_MARKER = "<!-- rcr-fix-pr for="      # body of a fix PR made for a fork PR
FOLLOWUP_MARKER = "<!-- rcr-followup for="


def variants(marker):
    return [marker, marker.replace("<!-- rcr-", "<!-- inkling-", 1)]


def has(marker, text):
    """Is this marker (new or old spelling) in the text?"""
    return any(v in (text or "") for v in variants(marker))


def marker_re(marker):
    """Regex source that matches the marker in either spelling."""
    return "(?:" + "|".join(re.escape(v) for v in variants(marker)) + ")"

DRY_RUN = "--dry-run" in sys.argv or os.environ.get("RCR_DRY_RUN") == "1"
MAX_FILE_CHARS = 20_000


def env(name, default=None):
    value = os.environ.get(name)
    if value in (None, "") and name.startswith("RCR_"):
        value = os.environ.get("INKLING_" + name[4:])  # old name, still accepted
    return value if value not in (None, "") else default


def log(*args):
    print(*args, flush=True)


# --------------------------------------------------------------------------- GitHub


def gh(path, method="GET", body=None, accept="application/vnd.github+json"):
    url = path if path.startswith("http") else f"{GH_API}{path}"
    headers = {"Accept": accept, "User-Agent": "runpod-code-review", "X-GitHub-Api-Version": "2022-11-28"}
    token = env("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
    if accept.endswith("raw"):
        return raw.decode("utf-8", errors="replace")
    return json.loads(raw) if raw else None


def gh_paged(path):
    items, page = [], 1
    sep = "&" if "?" in path else "?"
    while True:
        batch = gh(f"{path}{sep}per_page=100&page={page}")
        items.extend(batch)
        if len(batch) < 100:
            return items
        page += 1


def safe_path(path):
    path = str(path or "").strip().lstrip("/")
    if not path or ".." in path.split("/") or "\x00" in path:
        raise ValueError(f"invalid path: {path!r}")
    return path


def get_file(repo, path, ref):
    """A file's full text at a commit, through the API (never a checkout of PR code)."""
    quoted = urllib.parse.quote(safe_path(path))
    return gh(f"/repos/{repo}/contents/{quoted}?ref={ref}", accept="application/vnd.github.raw")


def read_remote(repo, path, ref, limit=MAX_FILE_CHARS):
    try:
        text = get_file(repo, path, ref)
    except urllib.error.HTTPError as e:
        return f"(could not read {path} at {ref[:7]}: HTTP {e.code})"
    except ValueError as e:
        return f"({e})"
    return text if len(text) <= limit else text[:limit] + f"\n... (truncated at {limit} characters)"


def react(repo, comment_id, content):
    """Acknowledge a command comment; best effort."""
    if not comment_id or DRY_RUN:
        return
    try:
        gh(f"/repos/{repo}/issues/comments/{comment_id}/reactions", method="POST", body={"content": content})
    except urllib.error.HTTPError as e:
        log(f"could not react {content}: HTTP {e.code}")


def comment(repo, number, text):
    if DRY_RUN:
        log(f"\n----- comment on #{number} (dry run) -----\n{text}\n")
        return None
    return gh(f"/repos/{repo}/issues/{number}/comments", method="POST", body={"body": text})


class Status:
    """One comment that is posted once and then edited as work progresses."""

    def __init__(self, repo, number, marker=None):
        self.repo, self.number, self.marker, self.id = repo, number, marker, None
        if marker and not DRY_RUN:  # reuse the bot's existing comment with this marker
            for c in gh_paged(f"/repos/{repo}/issues/{number}/comments"):
                if c["user"]["login"] == BOT and marker in (c.get("body") or ""):
                    self.id = c["id"]

    prefix = ""

    def set(self, body):
        body = self.prefix + body
        if DRY_RUN:
            log(f"\n----- comment on #{self.number} (dry run) -----\n{body}\n")
        elif self.id:
            gh(f"/repos/{self.repo}/issues/comments/{self.id}", method="PATCH", body={"body": body})
        else:
            self.id = gh(f"/repos/{self.repo}/issues/{self.number}/comments", method="POST", body={"body": body})["id"]


# --------------------------------------------------------------------------- Inkling endpoint


def base_url():
    """The OpenAI-compatible base URL: RCR_BASE_URL, else a Runpod load-balanced endpoint's."""
    url = env("RCR_BASE_URL")
    if url:
        return url.rstrip("/")
    endpoint_id = env("RCR_ENDPOINT_ID")
    if not endpoint_id:
        sys.exit("set endpoint-id (or base-url) and runpod-api-key")
    return f"https://{endpoint_id}.api.runpod.ai/v1"


def _endpoint(path, body=None, timeout=360, root=False):
    """Call the endpoint. `path` is under the base URL (/chat/completions, /models); root=True is
    relative to the base URL without its /v1, for server-specific routes such as /info."""
    key = env("RUNPOD_API_KEY")
    if not key:
        sys.exit("runpod-api-key must be set")
    url = base_url()
    if root:
        url = url.removesuffix("/v1")
    req = urllib.request.Request(
        url + path,
        data=json.dumps(body).encode() if body is not None else None,
        method="POST" if body is not None else "GET",
        # Runpod's pod proxy (Cloudflare) rejects Python's default User-Agent with a 403 (error 1010).
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "User-Agent": "runpod-code-review"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


_model = {}


def model_id():
    """The model to ask for: the `model` input, else the first one the endpoint lists. None until known."""
    name = env("RCR_MODEL") or _model.get("id")
    if name:
        return name
    try:
        listed = _endpoint("/models", timeout=30).get("data") or []
        if listed:
            _model["id"] = listed[0].get("id")
    except Exception as e:
        log(f"could not list models yet: {str(e)[:100]}")
    return _model.get("id")


def model_name():
    """A readable name for comments: 'org/Inkling-2-Mini' -> 'Inkling 2 Mini'."""
    name = (model_id() or "").rsplit("/", 1)[-1].replace("-", " ").replace("_", " ").strip()
    return name or "AI model"


def resolve_effort(effort, model=None):
    """Reasoning effort to send, or None. `effort` is a value, or (value, default for Inkling models);
    other models get no reasoning parameter unless you set one."""
    explicit, fallback = effort if isinstance(effort, tuple) else (effort, None)
    if explicit not in (None, ""):
        return float(explicit)
    return fallback if "inkling" in (model or model_id() or "").lower() else None


def chat(body, effort, label="", attempts=30, delay=20):
    """POST /v1/chat/completions, retrying through a cold start (the first call can take minutes)."""
    started = time.time()
    for i in range(attempts):
        try:
            body = {k: v for k, v in body.items() if k not in ("model", "chat_template_kwargs")}
            model = model_id()
            if model:
                body["model"] = model
            level = resolve_effort(effort, model)
            if level is not None:
                body["chat_template_kwargs"] = {"reasoning_effort": level}
            resp = _endpoint("/chat/completions", body)
            if "choices" not in resp:
                raise RuntimeError(f"endpoint error: {json.dumps(resp)[:300]}")
            break
        except urllib.error.HTTPError as e:
            # A worker that is still starting can answer 400 once; a real bad request fails the third time.
            if e.code in (401, 403, 404, 422) or (e.code == 400 and i >= 2):
                raise
            log(f"{label} model not ready ({i + 1}/{attempts}): HTTP {e.code}")
        except (urllib.error.URLError, TimeoutError, RuntimeError, OSError) as e:
            log(f"{label} model not ready ({i + 1}/{attempts}): {str(e)[:150]}")
        time.sleep(delay)
    else:
        sys.exit("the model endpoint never became ready")
    usage = resp.get("usage") or {}
    reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
    log(f"{label} model call: {time.time() - started:.0f}s, finish={resp['choices'][0].get('finish_reason')}, "
        f"prompt={usage.get('prompt_tokens')}, output={usage.get('completion_tokens')} (reasoning {reasoning})")
    return resp


def endpoint_info():
    """GET /info: the GPU this run uses, if the endpoint offers it (the one in endpoint/ does).
    Best effort; call once a worker is warm."""
    try:
        return _endpoint("/info", timeout=30, root=True)
    except Exception as e:
        log(f"no endpoint info: {str(e)[:150]}")
        return {"unavailable": True}


def parse_json(content):
    """The model's JSON answer, tolerating text around it."""
    content = content or ""
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        start, end = content.find("{"), content.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(content[start:end + 1])
            except json.JSONDecodeError:
                pass
    return None


def tool_args(call):
    try:
        args = json.loads(call["function"].get("arguments") or "{}")
        return args if isinstance(args, dict) else {}
    except json.JSONDecodeError:
        return {}


# --------------------------------------------------------------------------- formatting


# Tags the prompts use to label who wrote what. Escaped inside untrusted text, so a PR or comment
# can't close its own block and open a fake one "by" the maintainer or the bot.
LABEL_TAGS = re.compile(r"<(/?)(comment|request|thread|description|repository_rules|file_map|"
                        r"where_changed_code_is_used|proposed_findings|untrusted_[a-z_]+)\b")


def defang(text):
    return LABEL_TAGS.sub(lambda m: f"&lt;{m.group(1)}{m.group(2)}", text or "")


def clean(text, limit=600):
    """Model output is shown on GitHub: stop @-mentions and fake hidden markers, keep it short."""
    text = str(text or "").replace("@", "@​").replace("<!--", "&lt;!--").replace("-->", "--&gt;")
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def code_block(text, limit=3_500, lang=""):
    """Code shown in a comment can't forge the bot's markers or break out of its fence."""
    text = text.replace("<!--", "<!-​-").replace("```", "`​``")
    if len(text) > limit:
        text = text[:limit] + "\n… (truncated)"
    return f"```{lang}\n{text}\n```"


def badges(info=None, seconds=None, extra=None):
    """One line naming the model and the Runpod GPU, shown at the top of each comment."""
    gpus = (info or {}).get("gpus") or []
    if gpus:
        name = gpus[0]["name"].removeprefix("NVIDIA ").removesuffix(" Server Edition")
        gpu = f"{len(gpus)}× {name}" if len(gpus) > 1 else name
        gpu = f"⚡ {gpu} · {gpus[0]['memory_gb']} GB"
    elif (info or {}).get("unavailable"):
        gpu = None
    else:
        gpu = "⚡ starting a GPU worker…"
    parts = [f"🧠 {model_name()}", gpu, "☁️ Runpod Serverless" if "runpod" in base_url() else None]
    parts = [p for p in parts if p]
    if extra:
        parts.append(extra)
    if seconds is not None:
        parts.append(f"⏱️ {seconds:.0f} s")
    return " · ".join(f"`{p}`" for p in parts)


COLD_START_NOTE = "Waking a GPU worker (a cold start can take a few minutes; seconds if it's warm)."
