#!/usr/bin/env bash
# One-shot setup. Usage:  bash ~/AIHack/crusttrace/setup_mac.sh gh/<owner>/<repo>
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
SPEC="${1:?Usage: bash setup_mac.sh gh/<owner>/<repo>}"
NAME="${SPEC##*/}"

echo "== 1/6 Clone through Entire"
cd ~/AIHack
if [ ! -d "$NAME/.git" ]; then entire repo clone "$SPEC"; fi
cd "$NAME"

echo "== 2/6 Enable Entire (Claude Code)"
entire enable --agent claude-code || entire enable

echo "== 3/6 Copy CrustTrace into the repo"
rsync -a --exclude setup_mac.sh --exclude .crusttrace --exclude .cognee_data --exclude .venv "$SRC"/ ./
git check-ignore -q .env || { echo "STOP: .env is not ignored by git"; exit 1; }
git add -A
if git diff --cached --name-only | grep -qx ".env"; then echo "STOP: .env is staged"; exit 1; fi
git commit -q -m "Import CrustTrace scaffold (designed and built with Claude)" || true
git log --oneline -1

echo "== 4/6 Python environment"
PY=""
for v in python3.13 python3.12 python3.11 python3.10; do command -v $v >/dev/null && PY=$v && break; done
if [ -z "$PY" ]; then
  if python3 -c 'import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] < (3,15) else 1)'; then PY=python3
  else echo "STOP: need Python 3.10-3.13. Run: brew install python@3.12"; exit 1; fi
fi
$PY -m venv .venv
source .venv/bin/activate
pip install -q --upgrade pip
pip install -q -r requirements.txt

echo "== 5/6 Doctor (LLM + Cognee check)"
python -m crusttrace.doctor

echo "== 6/6 Build Cognee memory (a few minutes)"
python -m crusttrace.load --reset

echo
echo "DONE. Start the app:  cd ~/AIHack/$NAME && source .venv/bin/activate && uvicorn crusttrace.app:app --port 8000"
echo "Then run the tracked tasks in docs/AGENT_TASKS.md with Claude Code, and push."
