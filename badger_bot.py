#!/usr/bin/env python3
"""
Badger Bot - Persistent task reminder system with Discord buttons.

Features:
- Polls badger-tasks.json for scheduled reminders
- Sends messages with interactive buttons (Done, Snooze, Skip)
- Persists state to survive restarts/hibernation
- Fires missed badgers on startup
- Pokes Whimsycat for context-aware follow-ups
"""

import os
import sys
import json
import asyncio
import subprocess
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
import discord
from discord import ui, ButtonStyle, Interaction
from discord.ext import tasks

# Set up logging to stdout (captured by nohup)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger('badger')

# === Configuration ===
BADGER_CHANNEL_ID = 1466622016340758631  # Badger Den
TASKS_FILE = Path.home() / "clawd" / "memory" / "badger-tasks.json"
STATE_FILE = Path.home() / "clawd" / "tools" / "badger" / "badger-state.json"
TOKEN_FILE = Path.home() / ".secrets" / "badger-bot-token.txt"
POLL_INTERVAL_SECONDS = 60
ESCALATION_INTERVALS = [0, 15, 30, 45, 60, 75, 90, 105, 120]  # Minutes after initial trigger
MENTION_USER_ID = 153130696670576641  # User to @ mention at high escalation

# Snooze options in minutes
SNOOZE_OPTIONS = {
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "2h": 120,
}

# === State Management ===

def load_state() -> dict:
    """Load daemon state from disk."""
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except json.JSONDecodeError:
            pass
    return {
        "task_states": {},  # task_id -> {last_ping, escalation_level, snoozed_until, message_id}
        "last_poll": None,
    }


def save_state(state: dict):
    """Persist state to disk."""
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, default=str))


def load_tasks() -> list:
    """Load tasks from badger-tasks.json."""
    if TASKS_FILE.exists():
        try:
            data = json.loads(TASKS_FILE.read_text())
            return data.get("tasks", [])
        except json.JSONDecodeError:
            pass
    return []


def save_tasks(tasks: list):
    """Save tasks back to badger-tasks.json."""
    TASKS_FILE.write_text(json.dumps({"tasks": tasks}, indent=2))


def parse_time(time_str: str) -> Optional[datetime]:
    """Parse ISO format time string."""
    if not time_str:
        return None
    try:
        # Handle various ISO formats
        time_str = time_str.replace("Z", "+00:00")
        if "+" not in time_str and "-" not in time_str[10:]:
            # Assume UTC if no timezone
            time_str += "+00:00"
        return datetime.fromisoformat(time_str)
    except ValueError:
        return None


def extract_task_id(interaction: Interaction) -> Optional[str]:
    """Extract task ID from message embed footer."""
    if interaction.message and interaction.message.embeds:
        embed = interaction.message.embeds[0]
        if embed.footer and embed.footer.text:
            # Footer format: "Task: task-id"
            return embed.footer.text.replace("Task: ", "")
    return None


# === Discord UI Components ===

def create_badger_view() -> ui.View:
    """Create the button view for badger messages."""
    view = ui.View(timeout=None)
    
    # Done button
    done_btn = ui.Button(label="Done ✅", style=ButtonStyle.success, custom_id="badger:done")
    view.add_item(done_btn)
    
    # Skip button
    skip_btn = ui.Button(label="Skip Today 🚫", style=ButtonStyle.secondary, custom_id="badger:skip")
    view.add_item(skip_btn)
    
    # Snooze dropdown
    snooze_select = ui.Select(
        placeholder="⏰ Snooze...",
        custom_id="badger:snooze",
        options=[
            discord.SelectOption(label="Snooze 15 min", value="15m", emoji="⏰"),
            discord.SelectOption(label="Snooze 30 min", value="30m", emoji="⏰"),
            discord.SelectOption(label="Snooze 1 hour", value="1h", emoji="⏰"),
            discord.SelectOption(label="Snooze 2 hours", value="2h", emoji="⏰"),
        ]
    )
    view.add_item(snooze_select)
    
    return view


# === Main Bot ===

class BadgerBot(discord.Client):
    """The Badger Bot - persistent task reminder system."""
    
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(intents=intents)
        self.state = load_state()
        self.badger_channel: Optional[discord.TextChannel] = None
        self._just_fired_missed = set()  # Track tasks fired in fire_missed_badgers
    
    async def setup_hook(self):
        """Set up persistent views and start background tasks."""
        # Start the polling loop
        self.poll_tasks.start()
    
    async def on_ready(self):
        logger.info(f"🦡 Badger Bot ready as {self.user}")
        self.badger_channel = self.get_channel(BADGER_CHANNEL_ID)
        if not self.badger_channel:
            logger.warning(f"Could not find Badger Den channel {BADGER_CHANNEL_ID}")
        else:
            logger.info(f"📢 Posting to #{self.badger_channel.name}")
        
        # Fire any missed badgers on startup
        await self.fire_missed_badgers()
    
    async def on_interaction(self, interaction: Interaction):
        """Handle all button/select interactions."""
        if interaction.type != discord.InteractionType.component:
            return
        
        custom_id = interaction.data.get("custom_id", "")
        
        if not custom_id.startswith("badger:"):
            return
        
        task_id = extract_task_id(interaction)
        if not task_id:
            await interaction.response.send_message("❌ Could not find task ID", ephemeral=True)
            return
        
        logger.info(f"Interaction: {custom_id} for task {task_id}")
        
        if custom_id == "badger:done":
            await self.handle_done(interaction, task_id)
        elif custom_id == "badger:skip":
            await self.handle_skip(interaction, task_id)
        elif custom_id == "badger:snooze":
            values = interaction.data.get("values", [])
            if values:
                await self.handle_snooze(interaction, task_id, values[0])
    
    @tasks.loop(seconds=POLL_INTERVAL_SECONDS)
    async def poll_tasks(self):
        """Poll tasks and fire badgers as needed."""
        if not self.badger_channel:
            logger.warning("No badger channel found, skipping poll")
            return
        
        now = datetime.now().astimezone()
        tasks_list = load_tasks()
        logger.info(f"Polling {len(tasks_list)} tasks at {now.isoformat()}")
        
        for task in tasks_list:
            if task.get("completed") or task.get("acknowledged"):
                continue
            
            task_id = task.get("id")
            if not task_id:
                continue
            
            # Skip if just fired in fire_missed_badgers (avoid double-fire)
            if task_id in self._just_fired_missed:
                self._just_fired_missed.discard(task_id)
                continue
            
            # Check deadline
            deadline = parse_time(task.get("deadline"))
            stop_at = parse_time(task.get("stopBadgeringAt"))
            
            if not deadline:
                continue
            
            # Don't badger if past stop time
            if stop_at and now > stop_at:
                continue
            
            # Get task state
            task_state = self.state["task_states"].get(task_id, {
                "last_ping": None,
                "escalation_level": 0,
                "snoozed_until": None,
                "message_id": None,
            })
            
            # Check if snoozed
            snoozed_until = parse_time(task_state.get("snoozed_until"))
            snooze_just_expired = False
            if snoozed_until:
                if now < snoozed_until:
                    continue  # Still snoozed
                else:
                    # Snooze just expired - should fire!
                    snooze_just_expired = True
                    task_state["snoozed_until"] = None  # Clear the snooze
            
            # Check if it's time to badger
            should_fire = False
            is_missed = False
            
            if snooze_just_expired:
                # Always fire when snooze expires
                should_fire = True
                logger.info(f"Snooze expired for {task_id}, firing!")
            elif now >= deadline:
                # Past deadline - check escalation
                last_ping = parse_time(task_state.get("last_ping"))
                escalation = task_state.get("escalation_level", 0)
                
                if not last_ping:
                    # Never pinged yet
                    should_fire = True
                    is_missed = (now - deadline).total_seconds() > 300  # 5 min grace
                elif escalation < len(ESCALATION_INTERVALS) - 1:
                    # Check if time for escalation
                    next_interval = ESCALATION_INTERVALS[escalation + 1]
                    if now >= deadline + timedelta(minutes=next_interval):
                        should_fire = True
                        task_state["escalation_level"] = escalation + 1
                else:
                    # Max escalation reached - keep firing every 15 min
                    # THE BADGERS NEVER STOP
                    if last_ping:
                        minutes_since_ping = (now - last_ping).total_seconds() / 60
                        if minutes_since_ping >= 15:
                            should_fire = True
                            task_state["escalation_level"] = escalation + 1  # Keep incrementing for chaos
            
            if should_fire:
                await self.fire_badger(task, task_state, is_missed)
                task_state["last_ping"] = now.isoformat()
                self.state["task_states"][task_id] = task_state
                save_state(self.state)
        
        self.state["last_poll"] = now.isoformat()
        save_state(self.state)
    
    @poll_tasks.before_loop
    async def before_poll(self):
        await self.wait_until_ready()
    
    async def fire_missed_badgers(self):
        """On startup, check for and fire any missed badgers."""
        now = datetime.now().astimezone()
        tasks_list = load_tasks()
        
        for task in tasks_list:
            if task.get("completed") or task.get("acknowledged"):
                continue
            
            task_id = task.get("id")
            deadline = parse_time(task.get("deadline"))
            stop_at = parse_time(task.get("stopBadgeringAt"))
            
            if not deadline or not task_id:
                continue
            
            if stop_at and now > stop_at:
                continue
            
            task_state = self.state["task_states"].get(task_id, {})
            last_ping = parse_time(task_state.get("last_ping"))
            
            # Check if snoozed
            snoozed_until = parse_time(task_state.get("snoozed_until"))
            if snoozed_until and now < snoozed_until:
                continue  # Still snoozed
            
            # If past deadline and never pinged (or last ping was before deadline)
            # OR if snooze just expired
            snooze_expired = snoozed_until and now >= snoozed_until
            if snooze_expired or (now >= deadline and (not last_ping or last_ping < deadline)):
                await self.fire_badger(task, task_state, is_missed=not snooze_expired)
                task_state["last_ping"] = now.isoformat()
                task_state["escalation_level"] = 0
                task_state["snoozed_until"] = None  # Clear snooze
                self.state["task_states"][task_id] = task_state
                self._just_fired_missed.add(task_id)  # Track to avoid double-fire
                save_state(self.state)
    
    async def fire_badger(self, task: dict, task_state: dict, is_missed: bool = False):
        """Send a badger message to the channel."""
        if not self.badger_channel:
            return
        
        task_id = task["id"]
        description = task.get("description", "Unknown task")
        why = task.get("why", "")
        escalation = task_state.get("escalation_level", 0)
        mention = ""
        
        # Build escalating message - increasingly unhinged
        if is_missed:
            title = "🦡 MISSED BADGER!"
            color = discord.Color.red()
            intro = "**This reminder was missed!** Time to catch up:"
        elif escalation == 0:
            title = "🦡 Gentle Nudge"
            color = discord.Color.blue()
            intro = "Hey! Just a friendly reminder:"
        elif escalation == 1:
            title = "🦡 Nudge Nudge"
            color = discord.Color.orange()
            intro = "Still on your radar? This needs attention:"
        elif escalation == 2:
            title = "🦡 Okay Seriously"
            color = discord.Color.red()
            intro = "This has been waiting a while now:"
        elif escalation == 3:
            title = "🦡🦡🦡 BADGER ATTACK"
            color = discord.Color.dark_red()
            intro = "**I WILL NOT BE IGNORED!**"
            mention = f"<@{MENTION_USER_ID}>"
        elif escalation == 4:
            title = "🦡🦡🦡🦡 THE BADGERS ARE MULTIPLYING"
            color = discord.Color.dark_red()
            intro = "**They're everywhere. You cannot escape.**"
            mention = f"<@{MENTION_USER_ID}>"
        elif escalation == 5:
            title = "🦡🦡🦡🦡🦡 BADGER SWARM IMMINENT"
            color = discord.Color.dark_red()
            intro = "**The council of badgers has convened. They are displeased.**"
            mention = f"<@{MENTION_USER_ID}>"
        elif escalation == 6:
            title = "🦡🦡🦡🦡🦡🦡 THIS IS YOUR FINAL WARNING"
            color = discord.Color.dark_red()
            intro = "**The badgers have lost patience. They're chewing through the walls.**"
            mention = f"<@{MENTION_USER_ID}>"
        elif escalation == 7:
            title = "🦡🦡🦡🦡🦡🦡🦡 MAXIMUM BADGER ACHIEVED"
            color = discord.Color.dark_red()
            intro = "**You have unlocked: LEGENDARY PROCRASTINATION.**\nThe badgers bow to your persistence. But they will not stop."
            mention = f"<@{MENTION_USER_ID}>"
        else:
            # Beyond level 7 - infinite badger chaos
            badger_count = min(escalation + 1, 20)  # Cap emoji at 20
            title = "🦡" * badger_count + " UNSTOPPABLE"
            color = discord.Color.dark_red()
            intros = [
                "**The badgers have transcended. They are eternal.**",
                "**At this point, the badgers are just impressed.**",
                "**Legend says this task will outlive us all.**",
                "**The badgers have started a union. They demand action.**",
                "**This badger has a mortgage now. It's been here so long.**",
                "**The badgers have written songs about your defiance.**",
                "**Archaeologists will find this badger in 1000 years.**",
            ]
            intro = intros[(escalation - 8) % len(intros)]
            mention = f"<@{MENTION_USER_ID}>"
        
        embed = discord.Embed(
            title=title,
            description=f"{intro}\n\n**{description}**",
            color=color,
        )
        
        if why:
            embed.add_field(name="Why this matters", value=why, inline=False)
        
        deadline = parse_time(task.get("deadline"))
        if deadline:
            embed.add_field(
                name="Deadline",
                value=f"<t:{int(deadline.timestamp())}:R>",
                inline=True
            )
        
        embed.set_footer(text=f"Task: {task_id}")
        
        # Create view with buttons
        view = create_badger_view()
        
        try:
            message = await self.badger_channel.send(content=mention if mention else None, embed=embed, view=view)
            task_state["message_id"] = message.id
            logger.info(f"Fired badger for {task_id} (escalation {escalation})")
            
            # Optionally poke Whimsycat for context
            if escalation >= 2:
                await self.poke_whimsycat(task)
        except Exception as e:
            logger.error(f"Error sending badger: {e}")
    
    async def poke_whimsycat(self, task: dict):
        """Poke Whimsycat to provide contextual follow-up."""
        try:
            description = task.get("description", "Unknown task")
            msg = f"🦡 Badger escalation for: {description}\nPlease provide context-aware encouragement!"
            subprocess.run(
                ["clawdbot", "message", "send", "--channel", "discord", 
                 "--target", str(BADGER_CHANNEL_ID), "--message", msg],
                capture_output=True,
                timeout=30
            )
            logger.info(f"Poked Whimsycat for task: {description}")
        except Exception as e:
            logger.error(f"Error poking Whimsycat: {e}")
    
    async def handle_done(self, interaction: Interaction, task_id: str):
        """Handle task completion."""
        tasks_list = load_tasks()
        for task in tasks_list:
            if task.get("id") == task_id:
                task["completed"] = True
                task["acknowledged"] = True
                save_tasks(tasks_list)
                break
        
        # Clear state
        if task_id in self.state["task_states"]:
            del self.state["task_states"][task_id]
            save_state(self.state)
        
        await interaction.response.send_message(
            f"✅ **Task completed!** Well done! 🎉",
            ephemeral=True
        )
        
        # Update original message
        try:
            embed = interaction.message.embeds[0] if interaction.message.embeds else None
            if embed:
                embed.color = discord.Color.green()
                embed.title = "✅ COMPLETED"
                await interaction.message.edit(embed=embed, view=None)
        except Exception as e:
            logger.error(f"Error updating message: {e}")
        
        logger.info(f"Task {task_id} marked as done")
    
    async def handle_skip(self, interaction: Interaction, task_id: str):
        """Handle skipping task for today."""
        now = datetime.now().astimezone()
        tomorrow = (now + timedelta(days=1)).replace(hour=8, minute=0, second=0, microsecond=0)
        
        task_state = self.state["task_states"].get(task_id, {})
        task_state["snoozed_until"] = tomorrow.isoformat()
        self.state["task_states"][task_id] = task_state
        save_state(self.state)
        
        await interaction.response.send_message(
            f"🚫 Skipped until tomorrow (<t:{int(tomorrow.timestamp())}:f>)",
            ephemeral=True
        )
        
        # Update original message
        try:
            embed = interaction.message.embeds[0] if interaction.message.embeds else None
            if embed:
                embed.color = discord.Color.greyple()
                embed.title = "⏭️ SKIPPED (until tomorrow)"
                await interaction.message.edit(embed=embed, view=None)
        except Exception as e:
            logger.error(f"Error updating message: {e}")
        
        logger.info(f"Task {task_id} skipped until tomorrow")
    
    async def handle_snooze(self, interaction: Interaction, task_id: str, duration: str):
        """Handle snoozing a task."""
        minutes = SNOOZE_OPTIONS.get(duration, 30)
        now = datetime.now().astimezone()
        snooze_until = now + timedelta(minutes=minutes)
        
        task_state = self.state["task_states"].get(task_id, {})
        task_state["snoozed_until"] = snooze_until.isoformat()
        task_state["escalation_level"] = 0  # Reset escalation on snooze
        self.state["task_states"][task_id] = task_state
        save_state(self.state)
        
        await interaction.response.send_message(
            f"⏰ Snoozed for {duration} (until <t:{int(snooze_until.timestamp())}:t>)",
            ephemeral=True
        )
        
        # Update original message
        try:
            embed = interaction.message.embeds[0] if interaction.message.embeds else None
            if embed:
                embed.color = discord.Color.gold()
                embed.title = f"⏰ SNOOZED (until <t:{int(snooze_until.timestamp())}:t>)"
                await interaction.message.edit(embed=embed, view=None)
        except Exception as e:
            logger.error(f"Error updating message: {e}")
        
        logger.info(f"Task {task_id} snoozed for {duration}")


def main():
    """Entry point."""
    if not TOKEN_FILE.exists():
        logger.error(f"Token file not found: {TOKEN_FILE}")
        logger.error("Please create a Discord bot and save its token there.")
        return
    
    token = TOKEN_FILE.read_text().strip()
    bot = BadgerBot()
    bot.run(token)


if __name__ == "__main__":
    main()
