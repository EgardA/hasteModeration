import datetime
import os
from pathlib import Path

import discord
from dotenv import load_dotenv
from langchain_core.runnables import RunnableLambda
from openrouter import OpenRouter

# Look for .env next to this script, then in the project root (local dev). On Fly.io the
# variables come from `fly secrets` instead, and a missing .env is simply skipped.
# load_dotenv never overrides variables that are already set.
script_dir = Path(__file__).resolve().parent
for env_dir in (script_dir, *script_dir.parents[:2]):
    load_dotenv(env_dir / ".env")

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
MOD_CHANNEL_ID = int(os.getenv("MOD_CHANNEL_ID", "0"))

or_client = OpenRouter(api_key=OPENROUTER_API_KEY)


def evaluate_message(message_text: str) -> dict:
    decision = or_client.alpha.decisions.create(
        model="perplexity/pplx-decider-v1.3:free",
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
    prob = decision.answers["is_disallowed"].noul
    return {"prob": prob, "should_timeout": prob > 0.75}


mod_pipeline = RunnableLambda(evaluate_message)

intents = discord.Intents.default()
intents.message_content = True
client = discord.Client(intents=intents)


@client.event
async def on_ready():
    print(f"Logged in as {client.user}")


@client.event
async def on_message(message: discord.Message):
    if message.author.bot or not message.guild or not message.content:
        return

    try:
        result = await mod_pipeline.ainvoke(message.content)
    except Exception as exc:
        print(f"Moderation error: {exc}")
        return

    print(
        f"Saw message in #{message.channel} from {message.author}: {message.content!r} "
        f"| disallowed={result['prob']:.2f}"
    )

    if result["should_timeout"] and isinstance(message.author, discord.Member):
        try:
            await message.delete()
        except discord.Forbidden:
            print("Missing Manage Messages permission to delete the message.")
        except discord.NotFound:
            pass  # Already deleted by another mod or bot

        try:
            await message.author.timeout(
                datetime.timedelta(minutes=15),
                reason="Auto-flagged spam/phishing by Decider gate",
            )
            print(f"Timed out {message.author} (disallowed={result['prob']:.2f})")
        except discord.Forbidden:
            print("Missing permission to timeout member; check role hierarchy.")

        mod_channel = client.get_channel(MOD_CHANNEL_ID)
        if isinstance(mod_channel, discord.TextChannel):
            excerpt = message.content[:500]
            await mod_channel.send(
                f"Deleted message and applied 15m timeout to {message.author.mention} (`{message.author.id}`) "
                f"in {message.channel.mention} (score: `{result['prob']:.2f}`)\n"
                f"Message: {excerpt}"
            )


client.run(DISCORD_TOKEN)