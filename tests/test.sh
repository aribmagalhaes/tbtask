#!/bin/sh
set -eu
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
candidate=${1:-/app}
logs=${2:-/logs/verifier}
mkdir -p "$logs"
exec "$here/private/run_verifier.sh" --candidate "$candidate" --docs "$here/public-docs" \
  --reward "$logs/reward.txt" --private-receipt "$logs/ofpr-receipt.json"
