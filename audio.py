"""Everything that talks to yt-dlp and FFmpeg lives here.

If the bot ever moves to Lavalink, this is the module to replace.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

import discord
import yt_dlp

log = logging.getLogger(__name__)

YTDL_OPTIONS = {
    "format": "bestaudio/best",
    "noplaylist": True,
    # Plain text (not a URL) becomes a YouTube search.
    "default_search": "ytsearch",
    "quiet": True,
    "no_warnings": True,
    "noprogress": True,
    # Bind to IPv4; IPv6 addresses get rate limited by YouTube more often.
    "source_address": "0.0.0.0",
}

FFMPEG_BEFORE_OPTIONS = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"
FFMPEG_OPTIONS = "-vn"

# YouTube stream URLs expire after roughly six hours. Refresh well before that so a
# song that sat in the queue for a while still plays.
STREAM_URL_MAX_AGE = 60 * 60

# Upper bound on the pre-roll wait, in case YouTube reports something absurd.
MAX_AVAILABLE_WAIT = 60


class TrackError(Exception):
    """A song couldn't be found or played. The message is safe to show in chat."""


@dataclass
class Track:
    title: str
    webpage_url: str
    duration: int | None
    requested_by: str
    stream_url: str | None = field(default=None, repr=False)
    resolved_at: float = field(default=0.0, repr=False)
    # Unix time when YouTube starts serving the stream (see _available_at).
    available_at: float = field(default=0.0, repr=False)

    @property
    def display(self) -> str:
        title = discord.utils.escape_markdown(self.title)
        if self.duration:
            return f"**{title}** `[{format_duration(self.duration)}]`"
        return f"**{title}**"


def format_duration(seconds: int | float) -> str:
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02}:{secs:02}" if hours else f"{minutes}:{secs:02}"


def _extract(query: str) -> dict:
    """Blocking yt-dlp lookup. Never downloads; only reads metadata and the stream URL."""
    try:
        with yt_dlp.YoutubeDL(YTDL_OPTIONS) as ydl:
            data = ydl.extract_info(query, download=False)
    except yt_dlp.utils.DownloadError as e:
        message = str(e).removeprefix("ERROR: ").strip()
        raise TrackError(message or "yt-dlp couldn't read that link.") from e

    if data and "entries" in data:
        # A search result or playlist: take the first playable entry.
        data = next((entry for entry in data["entries"] if entry), None)
    if not data:
        raise TrackError(f"Nothing found for `{query}`.")
    return data


def _available_at(data: dict) -> float:
    """When YouTube will start serving the stream.

    YouTube answers 403 Forbidden until the pre-roll ad would have finished playing,
    usually a few seconds after the lookup. yt-dlp reports that moment as
    `available_at`, and its own downloader sleeps until then; we have to do the same
    before handing the URL to FFmpeg.
    """
    formats = [data, *(data.get("requested_formats") or [])]
    return max(float(f.get("available_at") or 0) for f in formats)


async def resolve(query: str, *, requested_by: str) -> Track:
    """Look up a URL or search text and return a Track. Takes a second or two."""
    data = await asyncio.to_thread(_extract, query)
    return Track(
        title=data.get("title") or "Unknown title",
        webpage_url=data.get("webpage_url") or data.get("original_url") or query,
        duration=data.get("duration"),
        requested_by=requested_by,
        stream_url=data.get("url"),
        resolved_at=time.monotonic(),
        available_at=_available_at(data),
    )


async def create_source(track: Track, volume: float) -> discord.PCMVolumeTransformer:
    """Build the audio source for a track, refreshing its stream URL if it's old."""
    stale = time.monotonic() - track.resolved_at > STREAM_URL_MAX_AGE
    if track.stream_url is None or stale:
        data = await asyncio.to_thread(_extract, track.webpage_url)
        track.stream_url = data.get("url")
        track.resolved_at = time.monotonic()
        track.available_at = _available_at(data)
    if not track.stream_url:
        raise TrackError("yt-dlp didn't return a playable stream.")

    wait = track.available_at - time.time()
    if wait > 0:
        log.info("Waiting %.1fs for YouTube to release the stream of %r", wait, track.title)
        await asyncio.sleep(min(wait, MAX_AVAILABLE_WAIT))

    audio = discord.FFmpegPCMAudio(
        track.stream_url,
        before_options=FFMPEG_BEFORE_OPTIONS,
        options=FFMPEG_OPTIONS,
    )
    return discord.PCMVolumeTransformer(audio, volume=volume)
