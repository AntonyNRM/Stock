#!/bin/bash
# Start everything:   ./start.sh
#   Runs the dashboard in the background (it keeps running after you close Terminal) and opens Ollama
#   if the Local AI engine is selected. Open http://localhost:8000
#   ./start.sh --here   runs it in this Terminal window instead (Ctrl+C stops it)
set -e
cd "$(dirname "$0")"
LABEL="com.stocksignals.dashboard"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
[ -d .venv ] || python3 -m venv .venv

if [ "$1" != "--here" ] && systemctl --user cat stock-dashboard >/dev/null 2>&1; then      # Linux, set up with --autostart
  systemctl --user start stock-dashboard
  echo "Dashboard started. Open http://localhost:8000 (first scan takes 2-5 minutes)."
  exit 0
fi
if [ "$1" == "--here" ] || [ "$(uname)" != "Darwin" ]; then
  [ "$1" == "--here" ] && shift
  .venv/bin/pip install -q -r requirements.txt
  exec .venv/bin/python scripts/serve.py "$@"
fi

if [ ! -f "$PLIST" ]; then
  ./scripts/install_autostart.sh
else
  launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null || true
  launchctl kickstart "gui/$(id -u)/$LABEL"
fi
# Local AI engine picked in the top bar? Start Ollama now (the dashboard would also do it on first use)
if grep -q '"local"' data/ai_engine.json 2>/dev/null; then
  if [ -d /Applications/Ollama.app ]; then open -g -a Ollama
  elif command -v ollama >/dev/null; then (nohup ollama serve >> logs/ollama.log 2>&1 &)
  fi
  echo "Local AI: Ollama started."
fi
echo "Dashboard started. Open http://localhost:8000 (first scan takes 2-5 minutes)."
