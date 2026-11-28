#!/bin/sh
set -eu

tool=$(mktemp -d)
trap 'rm -rf -- "$tool"' EXIT
python3 -m venv "$tool/venv"
"$tool/venv/bin/pip" install 'uv==0.11.15'
uv="$tool/venv/bin/uv"
"$uv" sync --locked
"$uv" run --locked ruff check .
"$uv" run --locked pytest -q
"$uv" run --locked python -m scripts.measure_memory
"$uv" export --locked --no-dev --no-emit-project --quiet -o "$tool/requirements.txt"
"$uv" run --locked pip-audit --require-hashes -r "$tool/requirements.txt"
