#!/bin/bash
# Makes the dashboard start automatically when you log in to your Mac,
# and restart by itself if it ever crashes.
#   Install:    ./scripts/install_autostart.sh
#   Remove:     ./scripts/install_autostart.sh --remove
#   No start at login (start it yourself with ./start.sh):   ./scripts/install_autostart.sh --login-off
#   Start at login again:                                    ./scripts/install_autostart.sh --login-on
#   Let the Mac sleep again while the dashboard runs:        ./scripts/install_autostart.sh --sleep-ok
#   Keep the Mac awake while the dashboard runs (default):   ./scripts/install_autostart.sh --awake
#   Don't open the browser at login:                         ./scripts/install_autostart.sh --browser-off
#   Open the dashboard in the browser at login (default):    ./scripts/install_autostart.sh --browser-on
#   Logs:       logs/server.out  and  logs/server.log
set -e
if [ "$(id -u)" == "0" ]; then
  echo "Please run this WITHOUT sudo:  ./scripts/install_autostart.sh $*"
  echo "(If you already ran it with sudo, first run:  sudo chown -R \"\$(logname)\":staff ~/Library/LaunchAgents .)"
  exit 1
fi
cd "$(dirname "$0")/.."
DIR="$(pwd)"
LABEL="com.stocksignals.dashboard"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

BLABEL="com.stocksignals.browser"
BPLIST="$HOME/Library/LaunchAgents/$BLABEL.plist"
if [ "$1" == "--remove" ]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  launchctl bootout "gui/$(id -u)/$BLABEL" 2>/dev/null || true
  rm -f "$PLIST" "$BPLIST"
  echo "Auto-start removed. The dashboard is stopped."
  exit 0
fi

mkdir -p data
if [ "$1" == "--login-off" ]; then touch data/.no_login_start; fi
if [ "$1" == "--login-on" ]; then rm -f data/.no_login_start; fi
if [ "$1" == "--sleep-ok" ]; then touch data/.no_keep_awake; fi
if [ "$1" == "--awake" ]; then rm -f data/.no_keep_awake; fi
if [ "$1" == "--browser-off" ]; then touch data/.no_open_browser; fi
if [ "$1" == "--browser-on" ]; then rm -f data/.no_open_browser; fi
if [ -f data/.no_login_start ]; then RUNATLOAD="<false/>"; else RUNATLOAD="<true/>"; fi
# 24/7 server: caffeinate keeps the Mac from sleeping for as long as the dashboard runs
# (-s = no system sleep while on the charger, -i = no idle sleep). The screen may still turn off.
if [ -f data/.no_keep_awake ]; then AWAKE=""; else AWAKE="<string>/usr/bin/caffeinate</string><string>-s</string><string>-i</string>"; fi

[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
mkdir -p logs "$HOME/Library/LaunchAgents"

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    $AWAKE
    <string>$DIR/.venv/bin/python</string>
    <string>$DIR/scripts/serve.py</string>
  </array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>RunAtLoad</key>$RUNATLOAD
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$DIR/logs/server.out</string>
  <key>StandardErrorPath</key><string>$DIR/logs/server.out</string>
</dict></plist>
PLIST

plutil -lint "$PLIST" >/dev/null || { echo "The settings file $PLIST is broken. Please send me this output."; exit 1; }
DOMAIN="gui/$(id -u)"
# Unload the old copy and WAIT until macOS has really removed it (bootstrapping too early gives "5: Input/output error")
launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
for i in $(seq 1 20); do launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1 || break; sleep 0.5; done
OK=""
for i in 1 2 3; do
  if launchctl bootstrap "$DOMAIN" "$PLIST" 2>/dev/null; then OK=1; break; fi
  sleep 2
done
if [ -z "$OK" ] && launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then OK=1; fi     # already loaded: fine
if [ -z "$OK" ]; then
  launchctl load -w "$PLIST" 2>/dev/null && OK=1                                     # older way, still works
fi
if [ -z "$OK" ]; then
  echo "macOS would not load the background service. Try: log out and in again (or restart), then run this again."
  exit 1
fi
launchctl kickstart -k "$DOMAIN/$LABEL" 2>/dev/null || true

# Second small login item: waits until the dashboard answers, then opens it in the browser (once per login)
chmod +x scripts/open_browser.sh
launchctl bootout "$DOMAIN/$BLABEL" 2>/dev/null || true
rm -f "$BPLIST"
if [ ! -f data/.no_open_browser ] && [ ! -f data/.no_login_start ]; then
  cat > "$BPLIST" <<BPL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$BLABEL</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$DIR/scripts/open_browser.sh</string></array>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$DIR/logs/browser.out</string>
  <key>StandardErrorPath</key><string>$DIR/logs/browser.out</string>
</dict></plist>
BPL
  for i in $(seq 1 10); do launchctl print "$DOMAIN/$BLABEL" >/dev/null 2>&1 || break; sleep 0.5; done
  launchctl bootstrap "$DOMAIN" "$BPLIST" 2>/dev/null || launchctl load -w "$BPLIST" 2>/dev/null || \
    echo "(Could not set up the browser at login; open http://localhost:8000 yourself.)"
  echo "The browser opens the dashboard by itself at every login."
fi
if [ -f data/.no_login_start ]; then
  echo "Installed. The dashboard is running now, but will NOT start at login. Use ./start.sh and ./stop.sh."
else
  echo "Installed. The dashboard is running and will start on every login. Stop it any time with ./stop.sh"
fi
if [ -f data/.no_keep_awake ]; then
  echo "The Mac may sleep while the dashboard runs (trading pauses when it sleeps)."
else
  echo "The Mac stays awake while the dashboard runs. Keep it on the charger with the lid open."
fi
echo "Open: http://localhost:8000"
