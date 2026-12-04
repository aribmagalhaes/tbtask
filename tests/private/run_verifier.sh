#!/bin/sh
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
export PYTHONPATH="$root/verifier:$root/review:$root/generator_patch:$root/b06/review:$root/b06"
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1
exec python3 "$root/verifier/grade.py" --roster "$root/b06/review/production_roster.json" \
    --hashes "$root/review/graded_input_hashes.json" "$@"
