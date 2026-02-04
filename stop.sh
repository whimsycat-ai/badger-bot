#!/bin/bash
# Stop Badger Bot

PID=$(pgrep -f "badger_bot.py")
if [ -n "$PID" ]; then
    echo "🦡 Stopping Badger Bot (PID: $PID)..."
    kill $PID
    echo "✅ Stopped"
else
    echo "🦡 Badger Bot is not running"
fi
