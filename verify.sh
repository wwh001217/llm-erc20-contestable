#!/usr/bin/env bash
# One-command verification of this submission.
#
#   1. runs the state-machine tests against the GenVM shim
#   2. re-applies llm_erc20.patch to the pre-review revision and compares it
#      byte for byte with the shipped llm_erc20.py
#
# Nothing here talks to a chain: the on-chain trail lives in EVIDENCE.md.
set -eu

ROOT=$(cd "$(dirname "$0")" && pwd)
cd "$ROOT"

PY=${PYTHON:-}
if [ -z "$PY" ]; then
  if command -v python3 >/dev/null 2>&1; then PY=python3; else PY=python; fi
fi

echo "== 1/2  state-machine tests ($PY)"
"$PY" tests/test_llm_erc20.py | tail -n 3

echo "== 2/2  patch reproduces llm_erc20.py"
BASE=${BASE_REV:-51887ef}
if ! git rev-parse --verify --quiet "$BASE^{commit}" >/dev/null; then
  echo "SKIP  base revision $BASE is not in this clone (shallow?); run: git fetch --depth=1 origin $BASE"
  exit 0
fi

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
git show "$BASE:llm_erc20.py" | sed 's/\r$//' > "$TMP/orig.py"
cp "$TMP/orig.py" "$TMP/patched.py"
patch -s "$TMP/patched.py" < llm_erc20.patch
sed 's/\r$//' llm_erc20.py > "$TMP/expected.py"
cmp "$TMP/patched.py" "$TMP/expected.py"
echo "OK    llm_erc20.patch + $BASE:llm_erc20.py == llm_erc20.py ($(wc -l < llm_erc20.py) lines)"
