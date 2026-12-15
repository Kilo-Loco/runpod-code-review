#!/bin/sh
# One-command setup: ./setup.sh OWNER/REPO
# Deploys the Inkling endpoint, then sets the repo's variable and settings, adds the workflow file,
# and finally walks you through adding your Runpod API key as a secret. Needs: gh (logged in), uv.
# To use an endpoint you already have, skip the deploy:
#   ENDPOINT_ID=<id> ./setup.sh OWNER/REPO                  (a load-balanced endpoint)
#   BASE_URL=https://api.runpod.ai/v2/<id>/openai/v1 ./setup.sh OWNER/REPO   (any other)
set -eu
repo="${1:-}"
case "$repo" in */*) ;; *) echo "usage: ./setup.sh OWNER/REPO" >&2; exit 1;; esac
here=$(cd "$(dirname "$0")" && pwd)

say() { printf '\n==> %s\n' "$*"; }
ok() { printf '    ✓ %s\n' "$*"; }

command -v gh >/dev/null || { echo "install the GitHub CLI first: https://cli.github.com" >&2; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "run: gh auth login" >&2; exit 1; }
say "Setting up $repo as GitHub user $(gh api user --jq .login)"

endpoint_id="${ENDPOINT_ID:-}"
base_url="${BASE_URL:-}"
if [ -z "$endpoint_id" ] && [ -z "$base_url" ]; then
  command -v uv >/dev/null || { echo "install uv first: https://docs.astral.sh/uv" >&2; exit 1; }
  cd "$here/endpoint"
  if [ ! -x .venv/bin/rp ]; then
    say "Installing the Runpod tools (about a minute)"
    uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python "runpod>=2.4"
  fi
  say "Log in to Runpod (a browser window opens)"
  .venv/bin/rp login
  say "Deploying the model endpoint to Runpod. This takes a few minutes; Runpod's output follows."
  log=$(mktemp)
  ./deploy.sh 2>&1 | tee "$log"
  endpoint_id=$(awk '/^Endpoint ID:/ {print $3}' "$log")
  rm -f "$log"
  [ -n "$endpoint_id" ] || { echo "deploy did not finish: no endpoint ID was printed" >&2; exit 1; }
  ok "Endpoint ready: $endpoint_id"
  cd "$here"
fi

say "Saving the endpoint as a repo variable"
if [ -n "$endpoint_id" ]; then gh variable set RUNPOD_ENDPOINT_ID -R "$repo" --body "$endpoint_id"; fi
if [ -n "$base_url" ]; then gh variable set RUNPOD_BASE_URL -R "$repo" --body "$base_url"; fi

say "Allowing GitHub Actions to create pull requests (needed for /fix and follow-ups)"
if gh api -X PUT "repos/$repo/actions/permissions/workflow" -f default_workflow_permissions=read \
  -F can_approve_pull_request_reviews=true >/dev/null; then
  ok "Repo setting updated"
else
  echo "    Could not change it; turn on 'Allow GitHub Actions to create and approve pull requests' by hand."
fi

say "Adding the workflow file to the default branch"
branch=$(gh api "repos/$repo" --jq .default_branch)
wf=.github/workflows/runpod-code-review.yml
sha=$(gh api "repos/$repo/contents/$wf?ref=$branch" --jq .sha 2>/dev/null || true)
gh api -X PUT "repos/$repo/contents/$wf" -f message="Add Runpod Code Review" -f branch="$branch" \
  -f content="$(base64 < "$here/examples/runpod-code-review.yml" | tr -d '\n')" ${sha:+-f sha="$sha"} >/dev/null \
  || { echo "Could not push to $branch (protected?). Copy examples/runpod-code-review.yml to $wf yourself." >&2; exit 1; }
ok "Added $wf on $branch"

url="https://github.com/$repo/settings/secrets/actions/new"
say "Last step, in your browser: add your Runpod API key as a repo secret"
echo "    1. Runpod console > Settings > API Keys > Create API Key, with:"
echo "         Developer API: None    GraphQL API: None"
echo "         Serverless endpoints: Read/Write on your endpoint only, everything else None"
echo "    2. On $url"
echo "         Name: RUNPOD_API_KEY    Secret: the key    then click Add secret"
(open "$url" || xdg-open "$url") >/dev/null 2>&1 || true
while :; do
  names=$(gh secret list -R "$repo" --json name --jq '.[].name' 2>/dev/null) || { echo "    (could not check for the secret; make sure you added it)"; break; }
  echo "$names" | grep -qx RUNPOD_API_KEY && { ok "Found the RUNPOD_API_KEY secret"; break; }
  printf "    Press Enter once you have added it (Ctrl-C to stop) "
  read -r _ < /dev/tty || break
done

say "Done. Open a PR in $repo, or comment /review on an existing one."
