#!/usr/bin/env bash
# Judges' check from a fresh clone:  bash scripts/verify.sh
# Sets up .venv, checks the LLM and Cognee, checks the sample data, builds memory if needed,
# then runs eval scenario S1 (Mission: soggy, sour pizza -> sauce lot B-114). Prints PASS or FAIL.
set -euo pipefail
cd "$(dirname "$0")/.."

fail() { echo "FAIL: $*" >&2; exit 1; }
step() { echo; echo "== $*"; }

step "1/6 Python environment"
if [ ! -x .venv/bin/python ]; then
  if command -v uv >/dev/null 2>&1; then
    uv venv --python 3.12 .venv
  else
    PY=""
    for v in python3.13 python3.12 python3.11 python3.10; do command -v "$v" >/dev/null 2>&1 && PY=$v && break; done
    [ -n "$PY" ] || fail "need Python 3.10-3.13 (or install uv: https://docs.astral.sh/uv/)"
    "$PY" -m venv .venv
  fi
fi
.venv/bin/python -c 'import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] < (3, 14) else 1)' \
  || fail ".venv must use Python 3.10-3.13. Delete .venv and run this script again"
if command -v uv >/dev/null 2>&1; then uv pip install -q --python .venv/bin/python -r requirements.txt
else .venv/bin/python -m pip install -q -r requirements.txt; fi
PY=.venv/bin/python

step "2/6 AIsa key"
[ -f .env ] || fail ".env is missing. Run: cp .env.example .env   then put your AISA_API_KEY in it"
"$PY" -c 'import os, sys; from dotenv import load_dotenv; load_dotenv(); sys.exit(0 if os.getenv("AISA_API_KEY") else 1)' \
  || fail "AISA_API_KEY is empty in .env. Add your AIsa key (it is never printed or committed)"
echo "AISA_API_KEY is set"
NEED_LOAD=0; [ -d .cognee_data ] || NEED_LOAD=1   # doctor creates .cognee_data, so check before it runs

step "3/6 Doctor (LLM and Cognee)"
DOC=$("$PY" -m crusttrace.doctor 2>&1) && RC=0 || RC=$?
grep -v '^AISA_API_KEY' <<<"$DOC" || true   # doctor echoes the start of the key: hide that line
{ [ "$RC" = 0 ] && ! grep -Eq 'FAIL|MISSING|Traceback' <<<"$DOC"; } || fail "doctor reported a problem (see above)"

step "4/6 Sample data check"
"$PY" eval/check_data.py || fail "sample data check"

step "5/6 Cognee memory"
if [ "$NEED_LOAD" = 1 ]; then "$PY" -m crusttrace.load --reset; else echo ".cognee_data/ exists, skipping the build"; fi

step "6/6 Eval scenario S1"
RESULT=FAIL
if OUT=$("$PY" -m crusttrace.eval --only S1 2>&1); then
  echo "$OUT"
  grep -Eq '^ +S1: .* OK$' <<<"$OUT" && RESULT=PASS
else
  echo "$OUT"   # includes the argparse error if this branch has no --only flag yet
fi
echo; echo "$RESULT: scenario S1 (expected sauce_lot=B-114 for Mission)"
[ "$RESULT" = PASS ]
