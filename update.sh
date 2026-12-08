#!/bin/bash
# One command to get the latest version from GitHub and restart the dashboard:   ./update.sh
# Your .env, data/ (trades, journal, cache) and .venv are kept.
set -e
cd "$(dirname "$0")"
BRANCH="${1:-claude/project-thread-ilhjh1}"
echo "Downloading latest code ($BRANCH) ..."
curl -sL "https://codeload.github.com/AntonyNRM/Stock/tar.gz/refs/heads/$BRANCH" | tar xz --strip-components=1 -C "$(pwd)"
chmod +x start.sh stop.sh update.sh scripts/install_autostart.sh scripts/install_local_ai.sh scripts/open_browser.sh
echo "Installing packages ..."
.venv/bin/pip install -q -r requirements.txt
.venv/bin/python -m pytest -q
if launchctl list | grep -q com.stocksignals.dashboard; then
  launchctl kickstart -k "gui/$(id -u)/com.stocksignals.dashboard"
  echo "Dashboard restarted. Open http://localhost:8000 (first scan takes 2-5 minutes)."
else
  echo "Dashboard is stopped. Start it with ./start.sh"
fi
