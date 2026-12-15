#!/bin/sh
# One-command setup: ./setup.sh OWNER/REPO
# Deploys the Inkling endpoint, then sets the repo's secret, variable and settings and adds the
# workflow file. Needs: gh (logged in), uv.
# To use an endpoint you already have, skip the deploy:
#   ENDPOINT_ID=<id> ./setup.sh OWNER/REPO                  (a load-balanced endpoint)
#   BASE_URL=https://api.runpod.ai/v2/<id>/openai/v1 ./setup.sh OWNER/REPO   (any other)
set -eu
repo="${1:-}"
case "$repo" in */*) ;; *) echo "usage: ./setup.sh OWNER/REPO" >&2; exit 1;; esac
here=$(cd "$(dirname "$0")" && pwd)
command -v gh >/dev/null || { echo "install the GitHub CLI first: https://cli.github.com" >&2; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "run: gh auth login" >&2; exit 1; }
echo "Setting up $repo as GitHub user $(gh api user --jq .login)"

endpoint_id="${ENDPOINT_ID:-}"
base_url="${BASE_URL:-}"
if [ -z "$endpoint_id" ] && [ -z "$base_url" ]; then
  command -v uv >/dev/null || { echo "install uv first: https://docs.astral.sh/uv" >&2; exit 1; }
  cd "$here/endpoint"
  [ -x .venv/bin/rp ] || { uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python "runpod>=2.4"; }
  echo "Log in to Runpod (opens a browser):"
  .venv/bin/rp login
  endpoint_id=$(./deploy.sh | awk '/^Endpoint ID:/ {print $3}')
  [ -n "$endpoint_id" ] || { echo "deploy did not print an endpoint ID" >&2; exit 1; }
  cd "$here"
fi

[ -z "$endpoint_id" ] || gh variable set RUNPOD_ENDPOINT_ID -R "$repo" --body "$endpoint_id"
[ -z "$base_url" ] || gh variable set RUNPOD_BASE_URL -R "$repo" --body "$base_url"
echo
echo "Last thing for you: add your Runpod API key as a repo secret."
echo "  1. Runpod console > Settings > API Keys > Create API Key, with:"
echo "       Developer API: None   GraphQL API: None"
echo "       Serverless endpoints: Read/Write on your endpoint only, everything else None"
echo "  2. Open https://github.com/$repo/settings/secrets/actions/new"
echo "     Name: RUNPOD_API_KEY    Secret: the key    then click Add secret"
(open "https://github.com/$repo/settings/secrets/actions/new" || xdg-open "https://github.com/$repo/settings/secrets/actions/new") >/dev/null 2>&1 || true
while :; do
  names=$(gh secret list -R "$repo" --json name --jq '.[].name' 2>/dev/null) || { echo "(could not check for the secret; make sure you added it)"; break; }
  echo "$names" | grep -qx RUNPOD_API_KEY && { echo "Found the RUNPOD_API_KEY secret."; break; }
  printf "Press Enter once you have added it (Ctrl-C to stop) "
  read -r _ < /dev/tty || break
done

# Lets /fix and follow-up PRs open pull requests.
gh api -X PUT "repos/$repo/actions/permissions/workflow" -f default_workflow_permissions=read \
  -F can_approve_pull_request_reviews=true >/dev/null || echo "Could not change the Actions setting; turn on 'Allow GitHub Actions to create and approve pull requests' by hand."

branch=$(gh api "repos/$repo" --jq .default_branch)
path=.github/workflows/runpod-code-review.yml
sha=$(gh api "repos/$repo/contents/$path?ref=$branch" --jq .sha 2>/dev/null || true)
gh api -X PUT "repos/$repo/contents/$path" -f message="Add Runpod Code Review" -f branch="$branch" \
  -f content="$(base64 < "$here/examples/runpod-code-review.yml" | tr -d '\n')" ${sha:+-f sha="$sha"} >/dev/null \
  || { echo "Could not push to $branch (protected?). Copy examples/runpod-code-review.yml to $path yourself." >&2; exit 1; }

echo
echo "Done. Open a PR in $repo, or comment /review on an existing one."
