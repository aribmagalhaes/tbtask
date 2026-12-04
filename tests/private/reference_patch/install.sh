#!/bin/sh
set -eu
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
"$here/../b06/reference_install/install.sh" "$1"
cp "$here"/cli.py "$here"/validation.py "$here"/ledger.py "$1/offerplan/reference/ofpr_reference/"
