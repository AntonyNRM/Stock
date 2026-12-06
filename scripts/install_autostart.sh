#!/bin/bash
# Makes the dashboard start automatically when you log in to your Mac,
# and restart by itself if it ever crashes.
#   Install:    ./scripts/install_autostart.sh
#   Remove:     ./scripts/install_autostart.sh --remove
#   Logs:       logs/server.out  and  logs/server.log
set -e
cd "$(dirname "$0")/.."
DIR="$(pwd)"
LABEL="com.stocksignals.dashboard"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

if [ "$1" == "--remove" ]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Auto-start removed. The dashboard is stopped."
  exit 0
fi

[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
mkdir -p logs "$HOME/Library/LaunchAgents"

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$DIR/.venv/bin/python</string>
    <string>$DIR/scripts/serve.py</string>
  </array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$DIR/logs/server.out</string>
  <key>StandardErrorPath</key><string>$DIR/logs/server.out</string>
</dict></plist>
PLIST

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Installed. The dashboard is running and will start on every login."
echo "Open: http://localhost:8000"
