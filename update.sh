#!/bin/bash
# One command to get the latest version from GitHub and restart the dashboard:   ./update.sh
# Your .env, data/ (trades, journal, cache) and .venv are kept.
set -e
cd "$(dirname "$0")"
BRANCH="${1:-claude/project-thread-ilhjh1}"
echo "Downloading latest code ($BRANCH) ..."
NEW="$(mktemp -d)"
bash scripts/get_code.sh "$BRANCH" "$NEW"   # length matters: see the end of this file                                  
if [ ! -f "$NEW/trader/__init__.py" ]; then echo "Download failed (branch $BRANCH not found?). Nothing changed."; rm -rf "$NEW"; exit 1; fi
# remove old code files that the new version no longer has (only .py in trader/, tests/, scripts/; data/ and .env are never touched)
for d in trader tests scripts; do
  [ -d "$d" ] || continue
  find "$d" -name "*.py" -type f | while read -r f; do
    [ -f "$NEW/$f" ] || { echo "  removing old file $f"; rm -f "$f"; }
  done
done
cp -R "$NEW"/. "$(pwd)"/
rm -rf "$NEW"
chmod +x start.sh stop.sh update.sh scripts/install_autostart.sh scripts/install_local_ai.sh scripts/open_browser.sh setup.sh backup.sh scripts/get_code.sh
echo "Installing packages ..."
.venv/bin/pip install -q -r requirements.txt
.venv/bin/python -m pytest -q
if launchctl list 2>/dev/null | grep -q com.stocksignals.dashboard; then
  launchctl kickstart -k "gui/$(id -u)/com.stocksignals.dashboard"
  echo "Dashboard restarted. Open http://localhost:8000 (first scan takes 2-5 minutes)."
elif systemctl --user is-active -q stock-dashboard 2>/dev/null; then
  systemctl --user restart stock-dashboard
  echo "Dashboard restarted. Open http://localhost:8000 (first scan takes 2-5 minutes)."
else
  echo "Dashboard is stopped. Start it with ./start.sh"
fi
# This script replaces itself while it runs, and bash reads on from the same position in the new copy. Keep everything
# above the "cp -R" line at the same number of bytes, or the first update to that version breaks halfway.
