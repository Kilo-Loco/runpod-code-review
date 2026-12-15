# Runpod Code Review

A GitHub Action that reviews every pull request with a panel of AI reviewers running on **your own
Runpod endpoint**, checked against your codebase and rules. It reports only what should stop a merge:

- 🛑 **Blocker**: must not enter the codebase (vulnerability, leaked secret, broken build, breaks your rules).
- 🟠 **Major**: fine to merge if a follow-up PR fixes it right away.

No nits, no style comments. Then you answer with one line, even from the GitHub phone app:

| Reply | What happens |
|---|---|
| `/approve` | Merges the reviewed commit. Refused while there are blockers. With majors, it also opens a follow-up PR that fixes them |
| `/fix <what to change>` | The bot makes the fix, reviews its own change, and pushes it. Also resolves merge conflicts. Contributors keep their commit credit |
| `/changes <note>` | Requests changes with your note |
| `/review` | Reviews the PR now |

## Setup

**1. Clone this repo** anywhere **outside your project**, such as `~/tools`. It's only a one-time
installer, and you can delete the clone afterwards. Nothing from it is added to your project except the
workflow file. You need the [GitHub CLI](https://cli.github.com), logged in.

```bash
git clone https://github.com/Kilo-Loco/runpod-code-review && cd runpod-code-review
```

**2. Run the setup script. Pick ONE of these three**, and replace `OWNER/REPO` with your repo (and
`<id>` with your endpoint's ID). The endpoint must serve a chat model through an OpenAI-compatible API
with tool calling, which vLLM does.

*A. I don't have an endpoint yet.* Deploys ours (Inkling 2 Mini on one GPU). Also needs
[uv](https://docs.astral.sh/uv) and a Runpod login in your browser:

```bash
./setup.sh OWNER/REPO
```

*B. I have a Runpod load-balanced endpoint* (served at `https://<id>.api.runpod.ai`):

```bash
ENDPOINT_ID=<id> ./setup.sh OWNER/REPO
```

*C. I have any other endpoint*, such as Runpod's vLLM serverless worker or a pod:

```bash
BASE_URL=https://api.runpod.ai/v2/<id>/openai/v1 ./setup.sh OWNER/REPO
```

It sets the variable, the repo setting and the workflow file, then pauses for the one step you do in
the browser: create a **Restricted** Runpod API key (Settings → API Keys) with *Serverless endpoints:
Read/Write on your endpoint only* and everything else None, and add it on the page it opens as a repo
secret named `RUNPOD_API_KEY`. Open a PR to try it.

**Or do it by hand:** add a `RUNPOD_API_KEY` secret (repo Settings → Secrets and variables → Actions) and a `RUNPOD_ENDPOINT_ID` (or `RUNPOD_BASE_URL`)
variable, turn on Settings → Actions → General → *Allow GitHub Actions to create and approve pull
requests*, and copy [examples/runpod-code-review.yml](examples/runpod-code-review.yml) to
`.github/workflows/`. The step that matters:

```yaml
- uses: Kilo-Loco/runpod-code-review@v1
  with:
    runpod-api-key: ${{ secrets.RUNPOD_API_KEY }}
    endpoint-id: ${{ vars.RUNPOD_ENDPOINT_ID }}   # or base-url: ${{ vars.RUNPOD_BASE_URL }}
    # model: meta-llama/Llama-3.3-70B-Instruct    # default: the first model the endpoint lists
```

**Public repo?** GitHub blocks `pull_request_target` until an Actions policy allows it:
Settings → Actions → Policies, add `.github/workflows/runpod-code-review.yml` with the events
`pull_request_target`, `issue_comment` and `workflow_dispatch`. Until then new PRs aren't reviewed
automatically, but `/review` works.

## What gets reviewed

```mermaid
flowchart TD
    A["PR opened or updated"] --> B["Automated checks<br/>leaked secrets, CI and script changes,<br/>dependency changes, merge conflicts"]
    B --> C["Codebase context from your base branch<br/>rule docs, file map, where changed code is used"]
    C --> D1["Security reviewer"]
    C --> D2["Correctness reviewer"]
    C --> D3["Codebase-fit reviewer"]
    D1 --> E["Evidence check<br/>every finding must quote a line from the PR"]
    D2 --> E
    D3 --> E
    E --> F["Judge<br/>merges duplicates, sets severity,<br/>marks earlier findings fixed"]
    F --> G{"Verdict"}
    G -->|"no findings"| H["Ready to merge"]
    G -->|"majors only"| I["Mergeable with a follow-up"]
    G -->|"any blocker"| J["Blocked"]
    H --> K["Check run, PR review, inline comments"]
    I --> K
    J --> K
```

- **Automated checks** don't use the model, so a PR can't talk its way past them. A leaked secret is always a blocker.
- **The three reviewers** run in parallel, each with read-only tools to read and search your base branch. They
  never run the PR's code. *Security:* injection, secrets, auth, supply chain, anything that doesn't match
  what the PR says. *Correctness:* does it work? *Fit:* does it go against your documented rules or the
  code's patterns?
- **The judge** keeps only blockers and majors. Nits, style and guesses are dropped.

## Good to know

- **Pick a capable model.** Reviews call tools and return structured JSON, so it needs tool calling and
  JSON-schema output. Larger models give better reviews. Reasoning models can get a
  `reasoning-effort` input (0.0–0.99); other models are sent no extra parameters.
- **Only the repo owner's comments are commands.** Change it with the `allowed-associations` input.
- **The PR's code is never run or checked out.** Only your base branch is read for context, and
  reviewers have read-only tools. `/fix` can only edit files the PR already changes.
- **Cost and speed.** Endpoints that scale to zero cost nothing idle. A review takes 1–2 minutes warm;
  after idle, add your endpoint's cold start (about 4 minutes for ours).
- **It's a triage aid, not a security guarantee.** You still press `/approve`.
- **Pin a commit for repos you care about.** The jobs hold your Runpod key and write access, so use
  `Kilo-Loco/runpod-code-review@<full commit sha>` instead of `@v1`.
- **Your own rules.** Add `.github/runpod-code-review.yml` with a `rules:` list, for example
  `- All database access goes through src/db/`. Breaking one is a blocker. `CONTRIBUTING.md`,
  `ARCHITECTURE.md` and `AGENTS.md` are read automatically.

MIT license. All inputs are listed in [action.yml](action.yml).
