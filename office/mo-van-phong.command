#!/bin/bash
# Double-click: start the AI office server if it is not running, then open it in the browser.
cd "$(dirname "$0")"
if ! curl -s -m 1 -o /dev/null http://127.0.0.1:4317/; then
  nohup python3 server.py > /tmp/ai-office.log 2>&1 &
  sleep 1
fi
open http://127.0.0.1:4317
