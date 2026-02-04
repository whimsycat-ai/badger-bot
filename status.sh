#!/bin/bash
# Check Badger Bot status

PID=$(pgrep -f "badger_bot.py")
if [ -n "$PID" ]; then
    echo "🦡 Badger Bot is RUNNING (PID: $PID)"
    echo ""
    echo "Recent logs:"
    tail -5 /tmp/badger-bot.log 2>/dev/null || echo "(no logs yet)"
    exit 0
else
    echo "🦡 Badger Bot is NOT RUNNING"
    exit 1
fi
