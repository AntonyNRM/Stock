#!/bin/bash
# Stop everything:   ./stop.sh
#   Stops the dashboard (and its FinBERT / Chronos models), unloads the Ollama models from memory
#   and quits Ollama, so the Mac is fast again. Start again with ./start.sh
#   Open trades stay saved; they are checked again when you start.
cd "$(dirname "$0")"
LABEL="com.stocksignals.dashboard"

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null && echo "Dashboard stopped." || echo "Dashboard was not running in the background."
pkill -f "scripts/serve.py" 2>/dev/null && echo "Stopped a dashboard started with ./start.sh --here." || true

if command -v ollama >/dev/null || [ -x /Applications/Ollama.app/Contents/Resources/ollama ]; then
  OL="$(command -v ollama || echo /Applications/Ollama.app/Contents/Resources/ollama)"
  for m in $("$OL" ps 2>/dev/null | awk 'NR>1 {print $1}'); do
    "$OL" stop "$m" 2>/dev/null && echo "Unloaded $m from memory."
  done
fi
osascript -e 'quit app "Ollama"' 2>/dev/null || true
pkill -f "ollama serve" 2>/dev/null || true
pkill -f "ollama runner" 2>/dev/null || true
echo "Ollama stopped. Everything is off."
if [ ! -f data/.no_login_start ]; then
  echo "Note: the dashboard still starts by itself at login. To stop that: ./scripts/install_autostart.sh --login-off"
fi
