# Runpod Code Review

A GitHub Action that reviews every pull request with a panel of AI reviewers
([Inkling 2 Mini](https://huggingface.co/thinkingmachines/Inkling-2-Mini) on your own Runpod endpoint),
checked against your codebase and rules. It reports only what should stop a merge:

- 🛑 **Blocker**: must not enter the codebase (vulnerability, leaked secret, broken build, breaks your rules).
- 🟠 **Major**: fine to merge if a follow-up PR fixes it right away.

No nits, no style comments. You then answer with one line, even from the GitHub phone app:

| Reply | What happens |
|---|---|
| `/approve` | Merges the reviewed commit. Refused while there are blockers. With majors, it also opens a follow-up PR that fixes them |
| `/fix <what to change>` | The bot makes the fix itself, reviews its own change, and pushes it. Also resolves merge conflicts. Contributors keep their commit credit |
| `/changes <note>` | Requests changes with your note |
| `/review` | Reviews the PR now |

## Setup

You need a [Runpod](https://runpod.io) account, the [GitHub CLI](https://cli.github.com) (logged in) and [uv](https://docs.astral.sh/uv).

```bash
git clone https://github.com/Kilo-Loco/runpod-code-review && cd runpod-code-review
./setup.sh OWNER/REPO
```

It deploys the model endpoint, then adds the secret, variable, repo setting and workflow file. The one
thing you do is paste a **Restricted** Runpod API key (Settings → API Keys, Read/Write on the new
endpoint only) when asked. Open a PR to try it.

Already have an endpoint? `INKLING_ENDPOINT_ID=<id> ./setup.sh OWNER/REPO` skips the deploy.
Reusing one endpoint for several repos is fine.

**Public repo?** GitHub blocks `pull_request_target` until an Actions policy allows it:
Settings → Actions → Policies, add `.github/workflows/runpod-code-review.yml` with the events
`pull_request_target`, `issue_comment` and `workflow_dispatch`. Until then new PRs aren't reviewed
automatically, but `/review` works.

## Good to know

- **Only the repo owner's comments are commands.** Change it with the `allowed-associations` input.
- **The PR's code is never run or checked out.** Only your base branch is read for context, and
  reviewers have read-only tools. `/fix` can only edit files the PR already changes.
- **Cost and speed.** The endpoint scales to zero, so you pay only while it reviews. A review takes
  1–2 minutes; the first one after idle takes about 4 for the cold start.
- **It's a triage aid, not a security guarantee.** You still press `/approve`.
- **Pin a commit for repos you care about.** The jobs hold your Runpod key and write access, so use
  `Kilo-Loco/runpod-code-review@<full commit sha>` instead of `@v1`.
- **Your own rules.** Add `.github/runpod-code-review.yml` with a `rules:` list, for example
  `- All database access goes through src/db/`. Breaking one is a blocker. `CONTRIBUTING.md`,
  `ARCHITECTURE.md` and `AGENTS.md` are read automatically.

MIT license. Other inputs are listed in [action.yml](action.yml).
