import logging
import os
import sys
from pathlib import Path

import discord
from discord.ext import commands
from dotenv import load_dotenv

from cog import Music

log = logging.getLogger("musicbot")

# Older setup kept the token in a text file next to the project folder.
LEGACY_TOKEN_FILE = Path(__file__).resolve().parent.parent / "DiscordBot2Token.txt"


def load_token() -> str:
    load_dotenv()
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if token:
        return token
    if LEGACY_TOKEN_FILE.exists():
        return LEGACY_TOKEN_FILE.read_text(encoding="utf-8").strip()
    sys.exit("No bot token: set DISCORD_TOKEN in the environment or in a .env file.")


class MusicBot(commands.Bot):
    async def setup_hook(self) -> None:
        await self.add_cog(Music(self))

    async def on_ready(self) -> None:
        log.info("Logged in as %s (prefix %r)", self.user, self.command_prefix)

    async def on_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        # The default prefix "<" also starts mentions and custom emoji, so unknown
        # commands are expected and shouldn't fill the log.
        if isinstance(error, commands.CommandNotFound):
            return
        await super().on_command_error(ctx, error)


def main() -> None:
    token = load_token()
    intents = discord.Intents.default()
    intents.message_content = True
    bot = MusicBot(
        command_prefix=os.getenv("COMMAND_PREFIX", "<"),
        intents=intents,
        # Song titles end up in messages; never let them ping anyone.
        allowed_mentions=discord.AllowedMentions.none(),
    )
    if os.getenv("DEBUG_VOICE"):
        # Voice handshake and DAVE (end-to-end encryption) details; noisy, for debugging only.
        for name in ("discord.voice_state", "discord.voice_client", "discord.gateway"):
            logging.getLogger(name).setLevel(logging.DEBUG)
    bot.run(token, root_logger=True)


if __name__ == "__main__":
    main()
