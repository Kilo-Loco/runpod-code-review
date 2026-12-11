# Runpod Code Review

A GitHub Action that reviews pull requests with a panel of [Inkling 2 Mini](https://huggingface.co/thinkingmachines/Inkling-2-Mini)
agents running on your own Runpod Serverless endpoint. It reports only what should stop a merge,
and you act on it with a one-line reply, including from the GitHub phone app.

For example, its review of a PR whose Makefile fix didn't work:

```
### Runpod code review: 🛑 Blocked: 1 blocker, 2 majors
`🧠 Inkling 2 Mini` · `⚡ RTX PRO 6000 Blackwell · 96 GB` · `☁️ Runpod Serverless` · `⏱️ 77 s`

🛑 Blockers: must be fixed before this can merge
1. container-up already-running guard does not stop the recreate path · app/Makefile
   Each recipe line runs in its own shell, so the guard's `exit 0` only ends that guard shell;
   make then proceeds to `docker rm -f` and `docker run -d`, force-removing the running container.

🟠 Majors: fine to merge if a follow-up PR fixes them right away
1. README docs contradict new container-up behavior · app/README.md
   ...
```

| Reply | What happens |
|---|---|
| `/review` | Reviews the PR now, for example one opened before you installed the action |
| `/approve` | Merges the exact commit that was reviewed. **Refused while there are blockers.** With majors, it merges and opens a follow-up PR that fixes them |
| `/changes <note>` | Requests changes with your note. The author makes the fix |
| `/fix <what to change>` | Inkling makes the fix itself. It reads the whole thread, so `/fix the Makefile issue you raised` works, and a bare `/fix` fixes the review's findings |

Only comments from the repo owner count. To change that, set the `allowed-associations` input
*and* the matching `author_association` checks in the workflow's job conditions; the example
workflow shows how.

## Set up

### 1. Deploy the model endpoint (once per Runpod account)

```bash
git clone https://github.com/Kilo-Loco/runpod-code-review && cd runpod-code-review/endpoint
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python "runpod>=2.4"
.venv/bin/rp login
./deploy.sh
```

`deploy.sh` prints the endpoint ID. The endpoint scales to zero, so you pay only while it reviews.
See [endpoint/README.md](endpoint/README.md) for details.

### 2. Make a Runpod API key just for GitHub

In the Runpod console, go to **Settings → API Keys → Create API Key** and choose **Restricted**:
- your Inkling endpoint: **Read/Write**
- everything else: **None**

Then a leaked key can only call this one endpoint.

### 3. Add the key and endpoint ID to your repo

```bash
gh secret set RUNPOD_API_KEY -R OWNER/REPO
gh variable set INKLING_ENDPOINT_ID -R OWNER/REPO --body YOUR_ENDPOINT_ID
```

### 4. Add the workflow

Copy [examples/runpod-code-review.yml](examples/runpod-code-review.yml) to
`.github/workflows/runpod-code-review.yml` on your default branch. It has two jobs: reviews run
with read-only access to code, and only `/approve` and `/fix` can write.

`@v1` follows the latest v1 release. The jobs hold your Runpod key and write access to the repo,
so for a repo you care about, pin the action to a full commit SHA, which can't be moved:

```yaml
- uses: Kilo-Loco/runpod-code-review@<full commit sha> # v1
```

### 5. Two repo settings

- **Settings → Actions → General → Allow GitHub Actions to create and approve pull requests.**
  `/fix` needs this to open fix PRs for PRs from forks, and to open follow-up PRs.
- **Public repos:** GitHub blocks `pull_request_target` unless an Actions policy allows it. In
  **Settings → Actions → Policies**, add a policy for `.github/workflows/runpod-code-review.yml`
  that allows the `pull_request_target`, `issue_comment` and `workflow_dispatch` events. Without
  it, new PRs aren't reviewed automatically, but `/review` still works.

Open a PR to try it.

## How the review works

1. **Automated checks** that don't depend on the model:
   - **A leaked secret is always a blocker.**
   - Other risky patterns go to the panel as hints: CI changes, scripts, dependency changes, a
     download piped into a shell, `$` mistakes in Makefile recipes, and new links.
2. **Codebase context** from a checkout of your base branch. The PR's code is never checked out
   or run. The context includes:
   - your rule docs: `ARCHITECTURE.md`, `CONTRIBUTING.md`, `AGENTS.md`, `CLAUDE.md` and similar,
     at the root or in `docs/` or `.github/`
   - a map of the repo's files
   - where the symbols this PR changes are used elsewhere
3. **The panel.** Three reviewers run in parallel, each with one lens and read-only tools to read
   and search the codebase:
   - **Security:** injection, secrets, auth, network calls, CI and install-script changes, supply
     chain, and anything that doesn't match what the PR says.
   - **Correctness:** does it actually work?
   - **Codebase fit:** does it go against your documented rules or the patterns already in the
     code?
4. **Evidence check.** Every finding must quote a line from the PR. Findings whose quote isn't
   really there are dropped without asking the model.
5. **The judge** checks each remaining finding, merges duplicates, fixes severities, and keeps
   only:
   - 🛑 **Blocker:** must not enter the codebase. A vulnerability or malicious code, a leaked
     secret, something that breaks the build or a main feature, a change that doesn't do what
     the PR says, or a change against the documented architecture or rules.
   - 🟠 **Major:** should be fixed, but fine to merge if a follow-up PR fixes it right away.

   Nits, style and guesses are never reported.

| Verdict | `/approve` |
|---|---|
| ✅ Ready to merge | merges |
| 🟠 Mergeable with a follow-up | merges, then opens a PR that fixes the majors, or an issue if Inkling can't fix them |
| 🛑 Blocked | refuses. Use `/fix` or `/changes`, then `/approve` the new review |

### What you'll see on a PR

The timeline only grows. Nothing the bot posted earlier is rewritten.

- **A check run** named "Runpod code review" shows progress on the commit, then ends as pass
  (✅ ready), neutral (🟠 follow-up) or fail (🛑 blocked). It needs `checks: write`.
- **One PR review per reviewed commit** carries the verdict, what the PR does, and the blockers
  and majors, with inline comments on the lines they point at. From the second review on it also
  lists what changed since the last one (✔ resolved, ✖ still open). A blocked review requests
  changes; the next review dismisses it, and threads for fixed findings are resolved.
- **Your commands get a reply** that quotes the command. `/fix` shows its progress in one reply
  and, before showing you any code, has the panel review its own change and fix what it finds
  (up to two rounds). `/approve` on a review with majors replies "Merged… fixing N majors" and
  turns that reply into a link to the follow-up PR.

- **Merge conflicts.** The review says when a PR conflicts with its base branch, and `/approve`
  won't try to merge it. `/fix` merges the base branch into the PR branch (a normal merge commit,
  so history and authorship are kept) and has Inkling resolve only the conflicting hunks. It
  refuses binary files, files deleted on one side, renames, and more than 6 conflicting files.
  The panel checks the merge before it is pushed, like any other fix.

### House rules

Add `.github/runpod-code-review.yml` to give the panel rules that aren't written down elsewhere.
It's read as plain text, so any format works:

```yaml
rules:
  - All database access goes through src/db/; no raw SQL elsewhere.
  - New API routes need an auth check.
  - Don't add runtime dependencies without an issue discussing it first.
```

A change against one of these rules is a blocker.

## How it stays safe

- **The PR's code never runs.** Only your base branch is checked out, and it is only read. PR
  files are read through the GitHub API.
- **The reviewers can only read.** Their tools read files, list folders and search. The review
  job's token can't push or merge.
- **`/fix` can only edit, never run.** Its one write tool is an exact find-and-replace on files
  the PR already changes. It can't create files or touch `.github/`. The action's code, not the
  model, decides what gets committed and where. Every fix gets a fresh review and still needs
  your `/approve`.
- **PR content is untrusted data.** The title, description, commits, diff, file contents and
  comments from anyone but you are marked as untrusted. The model is told never to follow them,
  and an attempt to instruct the reviewers counts as a blocker.
- **Only a person merges.** `/approve` counts only from allowed accounts, and the merge is pinned
  to the reviewed commit, so GitHub refuses it if anything was pushed afterwards.
- **Comments can't be forged.** Model text has @-mentions defused and can't fake the hidden
  markers. Only markers in comments by `github-actions[bot]` count.

This is a triage aid, not a security guarantee.

## Contributors keep the credit

For a PR from a fork, `/fix` opens a fix PR on branch `inkling/fix-<n>` that contains every
commit from the original, unchanged, plus the fix. `/approve` merges fix PRs with a merge commit,
not a squash, so:
- the contributor's commits keep their author
- the original PR is marked as merged
- the contributor gets a thank-you comment

More `/fix` replies, on either PR, add to the same fix PR.

## Inputs

| Input | Default | |
|---|---|---|
| `runpod-api-key` | required | Runpod API key for the endpoint |
| `endpoint-id` | required | The Inkling endpoint ID |
| `github-token` | `github.token` | Token for the GitHub API |
| `commands` | `review,approve,changes,fix` | Which work this step handles |
| `pr-number` | | PR to review on `workflow_dispatch` |
| `allowed-associations` | `OWNER` | Whose comments count, e.g. `OWNER,MEMBER` |
| `merge-method` | `squash` | `squash`, `merge` or `rebase` (fix PRs always use `merge`) |
| `reasoning-effort` | `0.3` | Reviewer reasoning effort, 0.0 to 0.99 |

## Speed and cost

A warm review takes 1–2 minutes: three reviewers and a judge share one GPU worker, and vLLM batches
their requests. The first review after the endpoint has scaled to zero waits about 4 minutes for a
cold start, and the comment says so while it waits.

## Test locally

```bash
export RUNPOD_API_KEY=... INKLING_ENDPOINT_ID=... GITHUB_TOKEN=$(gh auth token)
python3 src/main.py --dry-run review --repo OWNER/REPO --pr 12 --base path/to/a/checkout
```

`--dry-run` prints the comments instead of posting them, and pushes nothing.

## License

MIT
