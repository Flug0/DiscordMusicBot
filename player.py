"""Per-server music player.

`GuildPlayer._run` is the only code that starts playback. Commands only change the
queue or stop the current song; the loop then decides what plays next. That keeps
skip, loop and prev from racing each other.
"""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from typing import Callable

import discord

from audio import Track, TrackError, create_source

log = logging.getLogger(__name__)

IDLE_TIMEOUT = 5 * 60  # leave voice after this long with nothing to play
HISTORY_LIMIT = 50


def ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


class GuildPlayer:
    def __init__(
        self,
        guild: discord.Guild,
        channel: discord.abc.Messageable,
        on_close: Callable[[GuildPlayer], None],
    ):
        self.guild = guild
        self.channel = channel  # where "Now playing" messages go
        self.queue: deque[Track] = deque()
        self.history: deque[Track] = deque(maxlen=HISTORY_LIMIT)
        self.current: Track | None = None
        self.loop = False
        self.volume = 0.5

        self._on_close = on_close
        self._skip_requested = False  # move on even if loop is on
        self._replay: Track | None = None  # set by previous()
        self._wakeup = asyncio.Event()  # something was queued
        self._track_done = asyncio.Event()
        self._now_playing_msg: discord.Message | None = None
        self._repeat_count = 1
        self._closing = False
        self._task = asyncio.create_task(self._run(), name=f"player-{guild.id}")

    # ---- state used by commands -------------------------------------------------

    @property
    def voice(self) -> discord.VoiceClient | None:
        return self.guild.voice_client  # type: ignore[return-value]

    @property
    def is_busy(self) -> bool:
        """True while a song is playing, paused or loading."""
        return self.current is not None

    def add(self, track: Track, *, front: bool = False) -> int:
        """Queue a track and return its position (1 = plays next)."""
        if front:
            self.queue.appendleft(track)
            position = 1
        else:
            self.queue.append(track)
            position = len(self.queue)
        self._wakeup.set()
        return position

    def skip(self) -> bool:
        """Skip the current song. Also turns loop off, so the next song isn't looped."""
        if self.current is None:
            return False
        self.loop = False
        self._skip_requested = True
        self._stop_voice()
        return True

    def previous(self) -> Track | None:
        """Play the last finished song now; the current one goes back to the front of the queue."""
        if not self.history:
            return None
        track = self.history.pop()
        if self.current is not None:
            self.queue.appendleft(self.current)
            self.current = None
        self._replay = track
        self._stop_voice()
        self._wakeup.set()
        return track

    def clear(self) -> int:
        count = len(self.queue)
        self.queue.clear()
        return count

    def toggle_loop(self) -> bool:
        self.loop = not self.loop
        return self.loop

    def set_volume(self, volume: float) -> None:
        self.volume = volume
        vc = self.voice
        if vc and isinstance(vc.source, discord.PCMVolumeTransformer):
            vc.source.volume = volume

    async def close(self) -> None:
        """Stop the player and leave voice. Safe to call more than once."""
        if self._closing:
            return
        self._closing = True
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass

    # ---- playback loop ----------------------------------------------------------

    def _stop_voice(self) -> None:
        vc = self.voice
        if vc and (vc.is_playing() or vc.is_paused()):
            vc.stop()  # fires the `after` callback, which wakes _play

    def _pick_next(self) -> Track | None:
        skip, self._skip_requested = self._skip_requested, False
        if self._replay is not None:
            track, self._replay = self._replay, None
            return track
        if self.current is not None:
            if self.loop and not skip:
                return self.current
            self.history.append(self.current)
            self.current = None
        return self.queue.popleft() if self.queue else None

    async def _next_track(self) -> Track | None:
        """Wait for something to play. Returns None after IDLE_TIMEOUT with nothing queued."""
        announce_empty = self.current is not None
        while True:
            self._wakeup.clear()
            track = self._pick_next()
            if track is not None:
                return track
            # Nothing left to loop: don't leave loop on for whatever gets played next.
            loop_cancelled = self.loop
            self.loop = False
            if announce_empty or loop_cancelled:
                announce_empty = False
                await self._send("Queue is empty, looping is off." if loop_cancelled else "Queue is empty.")
            try:
                await asyncio.wait_for(self._wakeup.wait(), IDLE_TIMEOUT)
            except asyncio.TimeoutError:
                return None

    async def _run(self) -> None:
        try:
            while True:
                track = await self._next_track()
                if track is None:
                    await self._send("Nothing to play for 5 minutes, leaving the voice channel.")
                    return
                try:
                    keep_going = await self._play(track)
                except Exception:
                    log.exception("Error while playing %r in %s", track, self.guild)
                    await self._send(f"Something went wrong playing {track.display}, skipping it.")
                    self.current = None
                    continue
                if not keep_going:
                    return
        finally:
            self._closing = True
            vc = self.voice
            if vc is not None:
                vc.stop()
                await vc.disconnect(force=True)
            self._on_close(self)

    async def _play(self, track: Track) -> bool:
        """Play one track to the end. Returns False if the bot is no longer in voice."""
        repeat = track is self.current
        self.current = track

        try:
            source = await create_source(track, self.volume)
        except TrackError as e:
            await self._send(f"Couldn't play {track.display}: {e}")
            self.current = None
            return True

        # Skip or prev may have been used while the stream was loading.
        if self.current is not track or self._skip_requested:
            source.cleanup()
            return True

        vc = await self._wait_for_voice()
        if vc is None:
            source.cleanup()
            self.current = None
            return False

        loop = asyncio.get_running_loop()
        self._track_done.clear()

        def after(error: Exception | None) -> None:
            if error:
                log.error("Playback error in %s: %s", self.guild, error)
            loop.call_soon_threadsafe(self._track_done.set)

        vc.play(source, after=after)
        await self._announce(track, repeat)
        await self._track_done.wait()
        return True

    async def _wait_for_voice(self) -> discord.VoiceClient | None:
        """Give a reconnecting voice client a few seconds before giving up."""
        for _ in range(20):
            vc = self.voice
            if vc is None:
                return None
            if vc.is_connected():
                return vc
            await asyncio.sleep(0.5)
        return None

    async def _announce(self, track: Track, repeat: bool) -> None:
        text = f"Now playing: {track.display} (requested by {track.requested_by})"
        if repeat and self._now_playing_msg is not None:
            self._repeat_count += 1
            try:
                await self._now_playing_msg.edit(
                    content=f"{text}, for the {ordinal(self._repeat_count)} time"
                )
                return
            except discord.HTTPException:
                pass  # message deleted; send a new one below
        self._repeat_count = 1
        self._now_playing_msg = await self._send(text)

    async def _send(self, content: str) -> discord.Message | None:
        try:
            return await self.channel.send(content)
        except discord.HTTPException:
            log.warning("Couldn't send message in %s", self.guild, exc_info=True)
            return None
