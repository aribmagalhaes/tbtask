#!/bin/sh
set -eu
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
app=${1:-/app}
test -r "$app/docs/grading_config.json"
mkdir -p "$app/offerplan/reference/ofpr_reference" "$app/offerplan/bin"
cp "$here"/ofpr_reference/*.py "$app/offerplan/reference/ofpr_reference/"
cp "$here/offerplan" "$app/offerplan/bin/offerplan"
chmod 755 "$app/offerplan/bin/offerplan"
