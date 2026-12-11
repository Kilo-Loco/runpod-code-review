"""Inkling 2 Mini as an OpenAI-compatible Runpod Flash endpoint.

The PR-review agent (and anything else that speaks the OpenAI chat API) calls this endpoint.
Each worker runs vLLM from the same image and flags as the "Inkling 2 Mini vLLM - 32GB" pod
template, behind a load-balanced Flash API that needs a Runpod API key.

Deploy:   rp flash deploy
Test:     python smoke_test.py
Remove:   rp flash undeploy --app inkling-pr-review
"""
import runpod

APP_NAME = "inkling-pr-review"
MODEL_ID = "thinkingmachines/Inkling-2-Mini"

# Weights (~20 GB) are staged on the host before the worker starts, so cold starts skip the download.
INKLING = runpod.Model(MODEL_ID)

VLLM_PORT = 8001  # the Flash runtime owns port 80; vLLM listens on localhost only
MAX_MODEL_LEN = 120_000  # what fits on a 32 GB card, as in the pod template
# Runpod ends a load-balanced request after 5.5 minutes; cap output so a long reasoning turn
# finishes well inside that. Callers can ask for less, never more.
MAX_TOKENS_CAP = 16_384

app = runpod.App(APP_NAME)


@app.api(
    name="inkling",
    image="vllm/vllm-openai:inkling-2-mini",
    # RTX 5090 first (cheapest card that fits); RTX PRO 6000 only if no 5090 is free.
    gpu=[runpod.GpuGroup.ADA_32_PRO, runpod.GpuGroup.BLACKWELL_96],
    workers=(0, 1),  # scale to zero when idle; one worker is plenty for PR reviews
    idle_timeout=300,  # stay warm for 5 min so an agent's follow-up calls skip the cold start
    model=INKLING,
    container_disk_gb=60,
    env={
        # vLLM startup (load + CUDA graph capture) can outlast the 420 s default.
        "RUNPOD_INIT_TIMEOUT": "1200",
        "HF_HUB_OFFLINE": "1",  # weights are pre-staged; never download on a worker
        # Flash's launcher pip-installs its runtime into the image's Python. Without this, pip
        # also upgrades fastapi/opentelemetry past what vLLM pins and breaks vLLM. The runtime's
        # own dependencies come from the deployed artifact instead (built for Python 3.14,
        # the vLLM image's interpreter: deploy with --python-version 3.14).
        "PIP_NO_DEPS": "1",
    },
)
class Inkling:
    @runpod.init
    def start(self):
        """Start vLLM in the background and wait until it serves requests."""
        import os
        import subprocess
        import time
        import urllib.request

        # The platform stages the weights in two layouts. vLLM reads the Hugging Face cache
        # natively (repo id + HF_HOME, offline); otherwise look for the folder with config.json.
        source = MODEL_ID
        if INKLING.hf_cache_path.exists():
            os.environ["HF_HOME"] = str(INKLING.hf_cache_path.parent.parent)
        elif INKLING.path.exists():
            configs = sorted(INKLING.path.rglob("config.json"), key=lambda p: len(p.parts))
            if configs:
                source = str(configs[0].parent)
        print(
            f"[inkling] hf cache exists={INKLING.hf_cache_path.exists()} "
            f"store exists={INKLING.path.exists()} source={source} "
            f"HF_HOME={os.environ.get('HF_HOME')}",
            flush=True,
        )

        cmd = [
            "vllm", "serve", source,
            "--served-model-name", MODEL_ID,
            "--host", "127.0.0.1",
            "--port", str(VLLM_PORT),
            "--tensor-parallel-size", "1",
            "--max-model-len", str(MAX_MODEL_LEN),
            "--reasoning-parser", "inkling",
            "--enable-auto-tool-choice",
            "--tool-call-parser", "inkling",
        ]
        # The Flash runtime ships its own packages (fastapi, aiohttp, ...). Keep them off vLLM's
        # import path so vLLM only sees the versions it was built with in the image.
        vllm_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        print(f"[inkling] starting: {' '.join(cmd)}", flush=True)
        self.proc = subprocess.Popen(cmd, env=vllm_env)

        deadline = time.time() + 1100
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"vLLM exited during startup with code {self.proc.returncode}")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{VLLM_PORT}/health", timeout=5) as r:
                    if r.status == 200:
                        print("[inkling] vLLM is ready", flush=True)
                        return
            except Exception:
                pass
            time.sleep(5)
        raise RuntimeError("vLLM did not become ready in time")

    def _call(self, method: str, path: str, body=None):
        import json
        import urllib.error
        import urllib.request

        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            f"http://127.0.0.1:{VLLM_PORT}{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=330) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            # Pass vLLM's own error body back so callers see why a request was rejected.
            try:
                return json.loads(e.read())
            except Exception:
                return {"error": {"message": str(e), "code": e.code}}

    @runpod.post("/v1/chat/completions")
    async def chat(self, body: dict):
        """OpenAI chat completions, including tool calls and separated reasoning."""
        import asyncio

        body = dict(body)
        body["model"] = MODEL_ID
        body["stream"] = False  # native Flash routes return one JSON response
        requested = body.get("max_tokens") or body.get("max_completion_tokens") or MAX_TOKENS_CAP
        body.pop("max_completion_tokens", None)
        body["max_tokens"] = min(int(requested), MAX_TOKENS_CAP)
        return await asyncio.to_thread(self._call, "POST", "/v1/chat/completions", body)

    @runpod.get("/v1/models")
    async def models(self):
        import asyncio

        return await asyncio.to_thread(self._call, "GET", "/v1/models")


    @runpod.get("/info")
    async def info(self):
        """What this worker runs on, for the PR comment's status line."""
        import os
        import subprocess

        gpus = []
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=10,
            ).stdout
            for line in out.strip().splitlines():
                name, mem = [x.strip() for x in line.split(",")]
                gpus.append({"name": name, "memory_gb": round(int(mem) / 1024)})
        except Exception:
            pass
        return {
            "model": MODEL_ID,
            "gpus": gpus,
            "max_model_len": MAX_MODEL_LEN,
            "datacenter": os.environ.get("RUNPOD_DC_ID"),
        }
