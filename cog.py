"""Music commands."""
from __future__ import annotations

import asyncio
import logging

import discord
from discord.ext import commands

from audio import TrackError, resolve
from player import GuildPlayer

log = logging.getLogger(__name__)

QUEUE_PAGE = 15  # songs listed by the queue command
VOICE_CONNECT_TIMEOUT = 15
VOICE_CONNECT_ATTEMPTS = 2


class UserError(commands.CommandError):
    """Something the user should fix. Shown in chat as is."""


class Music(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.players: dict[int, GuildPlayer] = {}
        self._connect_locks: dict[int, asyncio.Lock] = {}

    # ---- helpers ----------------------------------------------------------------

    def _player(self, ctx: commands.Context) -> GuildPlayer:
        player = self.players.get(ctx.guild.id)
        if player is None:
            raise UserError("I'm not playing anything right now.")
        return player

    async def _connect(self, ctx: commands.Context) -> GuildPlayer:
        """Join the author's voice channel if needed and return the server's player."""
        if ctx.author.voice is None or ctx.author.voice.channel is None:
            raise UserError("Join a voice channel first.")
        channel = ctx.author.voice.channel

        # One connection attempt per server at a time; a second <play while the first
        # is still connecting waits here instead of starting a competing handshake.
        lock = self._connect_locks.setdefault(ctx.guild.id, asyncio.Lock())
        async with lock:
            vc = ctx.voice_client
            player = self.players.get(ctx.guild.id)
            if vc is None:
                await self._join(ctx, channel)
            elif vc.channel != channel:
                if player is not None and player.is_busy:
                    raise UserError(f"I'm already playing in {vc.channel.mention}.")
                await vc.move_to(channel)
            return self._ensure_player(ctx, player)

    async def _join(self, ctx: commands.Context, channel: discord.VoiceChannel) -> None:
        """Connect to voice, retrying once: Discord sometimes never answers the first handshake."""
        for attempt in range(1, VOICE_CONNECT_ATTEMPTS + 1):
            try:
                await channel.connect(self_deaf=True, timeout=VOICE_CONNECT_TIMEOUT, reconnect=True)
                return
            except asyncio.TimeoutError:
                log.warning("Voice connect to %s timed out (attempt %d)", channel, attempt)
                if ctx.voice_client is not None:
                    await ctx.voice_client.disconnect(force=True)
        raise UserError("Couldn't connect to the voice channel (Discord didn't answer). Try again in a moment.")

    def _ensure_player(self, ctx: commands.Context, player: GuildPlayer | None) -> GuildPlayer:
        if player is None:
            player = GuildPlayer(ctx.guild, ctx.channel, on_close=self._forget)
            self.players[ctx.guild.id] = player
        player.channel = ctx.channel
        return player

    def _forget(self, player: GuildPlayer) -> None:
        if self.players.get(player.guild.id) is player:
            del self.players[player.guild.id]

    async def cog_check(self, ctx: commands.Context) -> bool:
        if ctx.guild is None:
            raise commands.NoPrivateMessage("Music commands only work in a server.")
        return True

    async def cog_unload(self) -> None:
        for player in list(self.players.values()):
            await player.close()

    async def cog_command_error(self, ctx: commands.Context, error: Exception) -> None:
        original = getattr(error, "original", error)
        if isinstance(original, (UserError, TrackError, commands.CheckFailure, commands.BadArgument)):
            await ctx.send(str(original))
        elif isinstance(original, commands.MissingRequiredArgument):
            await ctx.send(f"Usage: `{ctx.clean_prefix}{ctx.command.qualified_name} {ctx.command.signature}`")
        else:
            log.error("Command %s failed", ctx.command, exc_info=original)
            await ctx.send("Something went wrong, check the bot's log.")

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after) -> None:
        # Kicked or disconnected from voice by someone else: drop the player.
        if member.id == self.bot.user.id and after.channel is None:
            player = self.players.get(member.guild.id)
            if player is not None:
                await player.close()

    # ---- commands ---------------------------------------------------------------

    @commands.command(help="Join the voice channel you are in")
    async def join(self, ctx: commands.Context):
        await self._connect(ctx)
        await ctx.message.add_reaction("👋")

    @commands.command(aliases=["disconnect"], help="Leave the voice channel and clear the queue")
    async def leave(self, ctx: commands.Context):
        player = self.players.get(ctx.guild.id)
        if player is not None:
            await player.close()
        elif ctx.voice_client is not None:
            await ctx.voice_client.disconnect(force=True)
        else:
            raise UserError("I'm not in a voice channel.")
        await ctx.send("Bye!")

    @commands.command(aliases=["p"], help="Play a YouTube link or search; if something is playing, it plays next")
    async def play(self, ctx: commands.Context, *, query: str):
        player = await self._connect(ctx)
        async with ctx.typing():
            track = await resolve(query, requested_by=ctx.author.display_name)
        if player.is_busy:
            player.add(track, front=True)
            await ctx.send(f"Added {track.display} as next in queue.")
        else:
            player.add(track)

    @commands.command(help="Add a YouTube link or search to the end of the queue")
    async def add(self, ctx: commands.Context, *, query: str):
        player = await self._connect(ctx)
        async with ctx.typing():
            track = await resolve(query, requested_by=ctx.author.display_name)
        was_busy = player.is_busy
        position = player.add(track)
        if was_busy:
            await ctx.send(f"Added {track.display} to the queue (#{position}).")

    @commands.command(aliases=["next", "s"], help="Skip the current song")
    async def skip(self, ctx: commands.Context):
        player = self._player(ctx)
        was_looping = player.loop
        if not player.skip():
            raise UserError("Nothing is playing.")
        if was_looping:
            await ctx.send("Skipped, looping is off.")
        else:
            await ctx.message.add_reaction("⏭️")

    @commands.command(aliases=["back"], help="Replay the previous song")
    async def prev(self, ctx: commands.Context):
        player = self.players.get(ctx.guild.id)
        if player is None or not player.history:
            raise UserError("No previous song.")
        await self._connect(ctx)
        player.previous()
        await ctx.message.add_reaction("⏮️")

    @commands.command(help="Pause the current song")
    async def pause(self, ctx: commands.Context):
        vc = ctx.voice_client
        if vc is None or not vc.is_playing():
            raise UserError("Nothing is playing.")
        vc.pause()
        await ctx.message.add_reaction("⏸️")

    @commands.command(aliases=["unpause"], help="Resume a paused song")
    async def resume(self, ctx: commands.Context):
        vc = ctx.voice_client
        if vc is None or not vc.is_paused():
            raise UserError("Nothing is paused.")
        vc.resume()
        await ctx.message.add_reaction("▶️")

    @commands.command(help="Toggle looping the current song")
    async def loop(self, ctx: commands.Context):
        looping = self._player(ctx).toggle_loop()
        await ctx.send("Looping the current song." if looping else "Stopped looping.")

    @commands.command(help="Clear the queue (the current song keeps playing)")
    async def clear(self, ctx: commands.Context):
        count = self._player(ctx).clear()
        await ctx.send(f"Cleared {count} song{'s' if count != 1 else ''} from the queue.")

    @commands.command(aliases=["q"], help="Show the queue")
    async def queue(self, ctx: commands.Context):
        player = self.players.get(ctx.guild.id)
        if player is None or (player.current is None and not player.queue):
            raise UserError("Queue is empty.")
        lines = []
        if player.current is not None:
            loop_note = " (looping)" if player.loop else ""
            lines.append(f"Now playing: {player.current.display}{loop_note}")
        if player.queue:
            lines.append("")
            for i, track in enumerate(list(player.queue)[:QUEUE_PAGE], start=1):
                lines.append(f"{i}. {track.display}")
            hidden = len(player.queue) - QUEUE_PAGE
            if hidden > 0:
                lines.append(f"...and {hidden} more")
        else:
            lines.append("Nothing queued after this.")
        await ctx.send("\n".join(lines))

    @commands.command(aliases=["np"], help="Show the current song")
    async def nowplaying(self, ctx: commands.Context):
        player = self._player(ctx)
        if player.current is None:
            raise UserError("Nothing is playing.")
        track = player.current
        await ctx.send(f"Now playing: {track.display} (requested by {track.requested_by})\n<{track.webpage_url}>")

    @commands.command(aliases=["vol"], help="Show or set the volume (0-100)")
    async def volume(self, ctx: commands.Context, percent: int | None = None):
        player = self._player(ctx)
        if percent is None:
            await ctx.send(f"Volume: {round(player.volume * 100)}%")
            return
        if not 0 <= percent <= 100:
            raise UserError("Volume must be between 0 and 100.")
        player.set_volume(percent / 100)
        await ctx.send(f"Volume set to {percent}%.")

    @commands.command(hidden=True, help="Show voice connection details (for debugging silent audio)")
    async def voiceinfo(self, ctx: commands.Context):
        vc = ctx.voice_client
        if vc is None:
            raise UserError("I'm not in a voice channel.")
        conn = vc._connection  # discord.py internals; fine for a debug command
        start = vc.sequence
        await asyncio.sleep(1)
        sent = (vc.sequence - start) % 65536
        await ctx.send(
            "\n".join([
                f"Playing: {vc.is_playing()}, paused: {vc.is_paused()}",
                f"Audio packets sent in the last second: {sent} (50 is normal while playing)",
                f"Transport mode: `{conn.mode}`",
                f"DAVE version: {conn.dave_protocol_version}, encrypting: {conn.can_encrypt}",
                f"Voice privacy code: `{vc.voice_privacy_code}`",
            ])
        )

    @commands.command(help="Check that the bot is alive")
    async def ping(self, ctx: commands.Context):
        await ctx.send(f"Pong! {round(self.bot.latency * 1000)} ms")
