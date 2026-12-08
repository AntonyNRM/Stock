#!/bin/bash
# Run at login by the auto-start: waits until the dashboard answers (up to 10 minutes), then opens it.
URL="http://localhost:8000"
for i in $(seq 1 120); do
  if curl -s -o /dev/null --max-time 3 "$URL"; then
    open "$URL"
    echo "$(date '+%Y-%m-%d %H:%M:%S') opened $URL"
    exit 0
  fi
  sleep 5
done
echo "$(date '+%Y-%m-%d %H:%M:%S') dashboard did not answer in 10 minutes; not opening the browser"
