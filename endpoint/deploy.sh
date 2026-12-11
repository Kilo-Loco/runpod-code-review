#!/bin/sh
# Deploy the Inkling Flash app, then fix the container entrypoint.
#
# The vLLM image's ENTRYPOINT is `vllm serve`, so Flash's start script (`sh -c '...'`) would be
# handed to vLLM as arguments and the worker would crash-loop. Flash can't set an entrypoint, and
# every `rp flash deploy` resets it, so this script sets it to `env` (which just runs the command)
# after each deploy.
set -eu
cd "$(dirname "$0")"

RP=.venv/bin/rp

# The vLLM image runs Python 3.14; the artifact's compiled packages must match it.
out=$("$RP" flash deploy --python-version 3.14 2>&1) || { echo "$out"; exit 1; }
echo "$out"

endpoint_id=$(echo "$out" | awk '$1 == "inkling" && $2 == "api" {print $4}')
if [ -z "$endpoint_id" ]; then
  echo "could not find the inkling endpoint id in the deploy output" >&2
  exit 1
fi

"$RP" endpoint update "$endpoint_id" --entrypoint env
echo "entrypoint set to env on $endpoint_id"

echo
echo "Endpoint ID: $endpoint_id  (use it as the action's endpoint-id / INKLING_ENDPOINT_ID)"
