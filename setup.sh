#!/bin/sh
# One-command setup: ./setup.sh OWNER/REPO
# Deploys the model endpoint (skip with INKLING_ENDPOINT_ID=<id> to reuse one), then sets the
# repo's secret, variable and settings and adds the workflow file. Needs: gh (logged in), uv.
set -eu
repo="${1:-}"
case "$repo" in */*) ;; *) echo "usage: ./setup.sh OWNER/REPO" >&2; exit 1;; esac
here=$(cd "$(dirname "$0")" && pwd)
command -v gh >/dev/null || { echo "install the GitHub CLI first: https://cli.github.com" >&2; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "run: gh auth login" >&2; exit 1; }

endpoint_id="${INKLING_ENDPOINT_ID:-}"
if [ -z "$endpoint_id" ]; then
  command -v uv >/dev/null || { echo "install uv first: https://docs.astral.sh/uv" >&2; exit 1; }
  cd "$here/endpoint"
  [ -x .venv/bin/rp ] || { uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python "runpod>=2.4"; }
  echo "Log in to Runpod (opens a browser):"
  .venv/bin/rp login
  endpoint_id=$(./deploy.sh | awk '/^Endpoint ID:/ {print $3}')
  [ -n "$endpoint_id" ] || { echo "deploy did not print an endpoint ID" >&2; exit 1; }
  cd "$here"
fi

gh variable set INKLING_ENDPOINT_ID -R "$repo" --body "$endpoint_id"
echo
echo "Paste a Runpod API key for GitHub to use. Make it Restricted, with Read/Write on this one"
echo "endpoint only (Runpod console > Settings > API Keys). Nothing is echoed."
gh secret set RUNPOD_API_KEY -R "$repo"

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
