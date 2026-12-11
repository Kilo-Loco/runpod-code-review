# The Inkling endpoint

[Inkling 2 Mini](https://huggingface.co/thinkingmachines/Inkling-2-Mini) served by vLLM on a
Runpod [Flash](https://docs.runpod.io/sdk/overview) load-balanced endpoint. It speaks the OpenAI
chat API, with tool calling and the model's reasoning returned separately, so the review panel can
use it as a drop-in model. Deploy it once per Runpod account; every repo that uses the action can
share it.

```
main.py         Flash app: `inkling` API endpoint (vLLM on one RTX 5090, RTX PRO 6000 fallback)
deploy.sh       Deploys, then fixes the container entrypoint (see below). Always deploy with this.
smoke_test.py   Calls the deployed endpoint with a review-style prompt and a tool
```

## Deploy

From this folder:

```bash
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python "runpod>=2.4"
.venv/bin/rp login
./deploy.sh
.venv/bin/python smoke_test.py
```

`deploy.sh` prints the endpoint ID at the end. That ID is the action's `endpoint-id`.

Use `./deploy.sh`, not plain `rp flash deploy`. Using the stock vLLM image with Flash needs
three workarounds:

1. **Entrypoint.** The vLLM image's ENTRYPOINT is `vllm serve`, so Flash's start script gets
   passed to vLLM as arguments and the worker crash-loops. Flash can't set an entrypoint and
   resets it on every deploy, so `deploy.sh` sets it to `env` afterwards.
2. **Python 3.14.** The vLLM image runs Python 3.14, so the artifact is built with
   `--python-version 3.14`. A 3.12 build fails with a `pydantic_core` import error.
3. **`PIP_NO_DEPS=1`.** Flash's launcher pip-installs its runtime into the image's Python.
   Without this, pip upgrades fastapi and opentelemetry past what vLLM pins.

## How it behaves

- **Scales to zero.** Billing is per worker-second. A worker stays warm for 5 minutes after the
  last request so an agent's follow-up calls don't wait for a cold start.
- **Cold start takes a few minutes** while vLLM loads the pre-staged weights. Clients should
  retry "no workers available" errors. Weights load from the platform's Hugging Face cache
  (`HF_HOME`, offline), because the model-store folder has no top-level `config.json`.
- **Speed (one smoke test, RTX PRO 6000):** 299 output tokens, including 229 reasoning tokens,
  plus two parsed tool calls, in 3.8 s.
- **Every request needs a Runpod API key** (`Authorization: Bearer ...`). The vLLM server itself
  listens only inside the worker, so unlike the 32 GB pod template it is never open to the internet.
- **One response per request, no streaming.** Runpod ends a load-balanced request after 5.5
  minutes, so `max_tokens` is capped at 16,384.

## Routes

| Route | What it does |
|---|---|
| `POST /v1/chat/completions` | OpenAI chat completions, with `tools` and `reasoning_content` |
| `GET /v1/models` | Lists the served model |
| `GET /info` | The worker's GPU, shown in review comments |

## Remove

```bash
.venv/bin/rp flash undeploy --app inkling-pr-review
```
