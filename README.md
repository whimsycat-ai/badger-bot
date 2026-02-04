# 🦡 Badger Bot

A persistent Discord task reminder system with interactive buttons. Badgers won't let you forget!

## Features

- **Persistent polling** — Checks task file every 60 seconds
- **Interactive buttons** — Done ✅, Snooze ⏰, Skip Today 🚫
- **Escalating reminders** — Gentle → Firm → Urgent → BADGER ATTACK 🦡🦡🦡
- **Survives restarts** — State persisted to disk
- **Missed badger recovery** — Fires any missed reminders on startup
- **Snooze actually works** — Re-fires when snooze expires

## Setup

### 1. Create Discord Bot

1. Go to https://discord.com/developers/applications
2. Create new application: "Badger Bot"
3. Go to **Bot** tab → **Reset Token** → Copy it
4. Save token to `~/.secrets/badger-bot-token.txt` (or configure path in code)

### 2. Bot Permissions

Under OAuth2 → URL Generator, select:
- **Scopes:** `bot`
- **Bot Permissions:**
  - Send Messages
  - Embed Links
  - Read Message History

### 3. Configure

Edit `badger_bot.py` to set:
- `BADGER_CHANNEL_ID` — Discord channel for reminders
- `TASKS_FILE` — Path to your tasks JSON file
- `STATE_FILE` — Path for state persistence
- `TOKEN_FILE` — Path to bot token

### 4. Install & Run

```bash
# Create virtual environment
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Run
python badger_bot.py

# Or use the launcher script
./start.sh
```

## Task Format

Create a JSON file with your tasks:

```json
{
  "tasks": [
    {
      "id": "unique-task-id",
      "description": "What needs to be done",
      "why": "Why this matters (optional, shown in reminder)",
      "deadline": "2026-02-04T14:00:00+00:00",
      "stopBadgeringAt": "2026-02-04T18:00:00+00:00",
      "completed": false,
      "acknowledged": false
    }
  ]
}
```

| Field | Required | Description |
|-------|----------|-------------|
| `id` | ✅ | Unique identifier |
| `description` | ✅ | Task description (shown in embed) |
| `deadline` | ✅ | ISO 8601 datetime - when to start badgering |
| `stopBadgeringAt` | ❌ | Stop reminding after this time |
| `why` | ❌ | Motivation/context (helps with accountability!) |
| `completed` | ❌ | Set to `true` when done |
| `acknowledged` | ❌ | Set to `true` to stop badgering |

## Escalation Levels

| Level | Time After Deadline | Title |
|-------|---------------------|-------|
| 0 | Immediately | 🦡 Gentle Nudge |
| 1 | +15 min | 🦡 Nudge Nudge |
| 2 | +30 min | 🦡 Okay Seriously |
| 3 | +45 min | 🦡🦡🦡 BADGER ATTACK |

## Button Actions

- **Done ✅** — Marks task complete, stops badgering
- **Skip Today 🚫** — Snoozes until tomorrow 8am
- **Snooze** — Delays reminder (15m / 30m / 1h / 2h options)

## Scripts

| Script | Description |
|--------|-------------|
| `start.sh` | Start bot in background |
| `stop.sh` | Stop running bot |
| `status.sh` | Check if bot is running |

## Integration

The bot can optionally poke another system (like Clawdbot) at high escalation levels for context-aware follow-ups. See `poke_whimsycat()` function.

## License

MIT
