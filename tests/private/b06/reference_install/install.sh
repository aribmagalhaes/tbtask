#!/bin/sh
set -eu
source=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
target=$1
test -f "$target/docs/grading_config.json"
mkdir -p "$target/offerplan/bin" "$target/offerplan/reference/ofpr_reference"
cp "$source"/ofpr_reference/*.py "$target/offerplan/reference/ofpr_reference/"
cp "$source/reference_install/offerplan" "$target/offerplan/bin/offerplan"
chmod 755 "$target/offerplan/bin/offerplan"
