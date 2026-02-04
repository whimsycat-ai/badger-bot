#!/bin/bash
# Start Badger Bot in background

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# Check if already running
if pgrep -f "badger_bot.py" > /dev/null; then
    echo "🦡 Badger Bot is already running (PID: $(pgrep -f badger_bot.py))"
    exit 0
fi

# Create venv if needed
if [ ! -d "venv" ]; then
    echo "Creating virtual environment..."
    python3 -m venv venv
    source venv/bin/activate
    pip install discord.py
else
    source venv/bin/activate
fi

# Check for token
if [ ! -f "$HOME/.secrets/badger-bot-token.txt" ]; then
    echo "❌ Token not found at ~/.secrets/badger-bot-token.txt"
    echo "Please create a Discord bot and save its token there."
    exit 1
fi

# Start bot
echo "🦡 Starting Badger Bot..."
nohup python badger_bot.py > /tmp/badger-bot.log 2>&1 &
echo "🦡 Badger Bot started (PID: $!)"
echo "📋 Logs: tail -f /tmp/badger-bot.log"
