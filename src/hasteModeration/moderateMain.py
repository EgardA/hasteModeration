import asyncio
import datetime
import logging
import os
import sys
from pathlib import Path

import discord
from dotenv import load_dotenv
from openrouter import OpenRouter

# Look for .env next to this script, then in the project root (local dev). On Fly.io the
# variables come from `fly secrets` instead, and a missing .env is simply skipped.
# load_dotenv never overrides variables that are already set.
script_dir = Path(__file__).resolve().parent
for env_dir in (script_dir, *script_dir.parents[:2]):
    load_dotenv(env_dir / ".env")

log = logging.getLogger("hasteModeration")


# --- Configuration ---------------------------------------------------------------------

def _require(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        sys.exit(f"Missing required environment variable {name} (set it with `fly secrets set` or in .env).")
    return value


def _number(name: str, default: float, cast=float):
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return cast(raw)
    except ValueError:
        sys.exit(f"Environment variable {name} must be a number, got {raw!r}.")


DISCORD_TOKEN = _require("DISCORD_TOKEN")
OPENROUTER_API_KEY = _require("OPENROUTER_API_KEY")
MOD_CHANNEL_ID = _number("MOD_CHANNEL_ID", 0, int)  # 0 = no mod-channel alerts
MODEL = os.getenv("MODERATION_MODEL", "").strip() or "perplexity/pplx-decider-v1.3:free"
THRESHOLD = _number("MODERATION_THRESHOLD", 0.75)  # score above this gets actioned
TIMEOUT_MINUTES = _number("TIMEOUT_MINUTES", 15, int)

if not 0 <= THRESHOLD <= 1:
    sys.exit(f"MODERATION_THRESHOLD must be between 0 and 1, got {THRESHOLD}.")

or_client = OpenRouter(api_key=OPENROUTER_API_KEY)


# --- Classification --------------------------------------------------------------------

def evaluate_message(message_text: str) -> float:
    """Return the probability (0-1) that the message is disallowed. Blocking call."""
    decision = or_client.alpha.decisions.create(
        model=MODEL,
        state=message_text,
        questions={
            "is_disallowed": {
                "type": "noul",
                "instructions": (
                    "Does this message post spam, phishing links, credential/account scams, "
                    "or other unallowed content?"
                ),
                "criteria": {
                    "true": "Contains spam, phishing, malware/scam links, or prohibited content.",
                    "false": "Normal discussion, legitimate links, or harmless chatter.",
                },
            }
        },
    )
    return decision.answers["is_disallowed"].noul


# --- Mod-channel alerts with an Undo button --------------------------------------------

def quote_safely(text: str, limit: int = 500) -> str:
    """Put user text in a code block so links aren't clickable and markdown can't escape it."""
    text = text[:limit].replace("```", "`​`​`")
    return f"```\n{text}\n```"


class UndoTimeoutButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"undo-timeout:(?P<user_id>\d+)",
):
    """Removes the bot's timeout. Survives restarts because the user id is in the custom_id."""

    def __init__(self, user_id: int):
        super().__init__(
            discord.ui.Button(
                label="Undo timeout",
                style=discord.ButtonStyle.secondary,
                custom_id=f"undo-timeout:{user_id}",
            )
        )
        self.user_id = user_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["user_id"]))

    async def callback(self, interaction: discord.Interaction):
        if interaction.guild is None or not interaction.permissions.moderate_members:
            await interaction.response.send_message(
                "You need the Timeout Members permission to do that.", ephemeral=True
            )
            return

        try:
            member = interaction.guild.get_member(self.user_id) or await interaction.guild.fetch_member(self.user_id)
            await member.timeout(None, reason=f"Auto-moderation timeout undone by {interaction.user}")
        except discord.NotFound:
            await interaction.response.send_message("That member has left the server.", ephemeral=True)
            return
        except discord.Forbidden:
            await interaction.response.send_message(
                "I don't have permission to remove that timeout (check role hierarchy).", ephemeral=True
            )
            return

        log.info("Timeout on %s undone by %s", self.user_id, interaction.user)
        content = (interaction.message.content if interaction.message else "") + (
            f"\n**Timeout removed by {interaction.user.mention}.**"
        )
        await interaction.response.edit_message(content=content[:2000], view=None)


# --- Bot -------------------------------------------------------------------------------

class ModBot(discord.Client):
    async def setup_hook(self):
        self.add_dynamic_items(UndoTimeoutButton)


intents = discord.Intents.default()
intents.message_content = True
# Never let the bot ping anyone, even if it repeats an @everyone from a flagged message.
client = ModBot(intents=intents, allowed_mentions=discord.AllowedMentions.none())


def is_exempt(member: discord.Member) -> bool:
    """Staff who can already manage messages aren't checked."""
    return member.guild_permissions.manage_messages


async def moderate(message: discord.Message, *, edited: bool = False):
    if message.author.bot or not message.guild or not message.content:
        return
    if not isinstance(message.author, discord.Member) or is_exempt(message.author):
        return

    try:
        prob = await asyncio.to_thread(evaluate_message, message.content)
    except Exception:
        log.exception("Moderation check failed for message %s", message.id)
        return

    log.info(
        "Saw %smessage in #%s from %s: %r | disallowed=%.2f",
        "edited " if edited else "", message.channel, message.author, message.content, prob,
    )
    if prob <= THRESHOLD:
        return

    actions = []
    try:
        await message.delete()
        actions.append("deleted the message")
    except discord.Forbidden:
        log.warning("Missing Manage Messages permission to delete message %s.", message.id)
    except discord.NotFound:
        pass  # Already deleted by another mod or bot

    timed_out = False
    try:
        await message.author.timeout(
            datetime.timedelta(minutes=TIMEOUT_MINUTES),
            reason=f"Auto-flagged spam/phishing (score {prob:.2f})",
        )
        timed_out = True
        actions.append(f"applied a {TIMEOUT_MINUTES}m timeout")
        log.info("Timed out %s (disallowed=%.2f)", message.author, prob)
    except discord.Forbidden:
        log.warning("Missing permission to time out %s; check role hierarchy.", message.author)

    mod_channel = client.get_channel(MOD_CHANNEL_ID) if MOD_CHANNEL_ID else None
    if not isinstance(mod_channel, discord.TextChannel):
        return

    done = " and ".join(actions) if actions else "could not act (missing permissions)"
    view = None
    if timed_out:
        view = discord.ui.View(timeout=None)
        view.add_item(UndoTimeoutButton(message.author.id))

    await mod_channel.send(
        f"Flagged {'an edited ' if edited else 'a '}message from {message.author.mention} "
        f"(`{message.author.id}`) in {message.channel.mention} (score: `{prob:.2f}`): {done}.\n"
        f"{quote_safely(message.content)}",
        view=view,
    )


@client.event
async def on_ready():
    log.info("Logged in as %s", client.user)
    if MOD_CHANNEL_ID and not isinstance(client.get_channel(MOD_CHANNEL_ID), discord.TextChannel):
        log.warning("MOD_CHANNEL_ID %s is not a text channel the bot can see; alerts are off.", MOD_CHANNEL_ID)


@client.event
async def on_message(message: discord.Message):
    await moderate(message)


@client.event
async def on_message_edit(before: discord.Message, after: discord.Message):
    # Discord also sends edits when link previews load; only re-check real text changes.
    if before.content != after.content:
        await moderate(after, edited=True)


if __name__ == "__main__":
    client.run(DISCORD_TOKEN, root_logger=True)
