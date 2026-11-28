# DiscordMusicBot

A small Discord bot that plays music from YouTube in voice channels. Search by name or paste a link, queue songs, skip, loop and go back to the previous song.

It uses [discord.py](https://github.com/Rapptz/discord.py) for Discord, [yt-dlp](https://github.com/yt-dlp/yt-dlp) to find songs, and FFmpeg to decode the audio.

## Commands

The default prefix is `<`, so a command looks like `<play never gonna give you up`.

| Command | What it does |
|---|---|
| `<play <link or search>` (`<p`) | Joins your voice channel and plays the song. If something is already playing, the song plays next. |
| `<add <link or search>` | Adds the song to the end of the queue. |
| `<skip` (`<next`, `<s`) | Skips the current song. Also turns loop off. |
| `<prev` (`<back`) | Plays the previous song again. The current song goes back to the front of the queue. |
| `<loop` | Loops the current song, or stops looping. |
| `<queue` (`<q`) | Shows the current song and what's queued. |
| `<nowplaying` (`<np`) | Shows the current song and its link. |
| `<pause` / `<resume` | Pauses or resumes the current song. |
| `<volume [0-100]` (`<vol`) | Shows or sets the volume. |
| `<clear` | Clears the queue. The current song keeps playing. |
| `<join` / `<leave` | Joins your voice channel, or leaves and clears the queue. |
| `<ping` | Checks that the bot is alive. |
| `<help` | Lists all commands. |

The bot leaves the voice channel after 5 minutes with nothing to play.

## Set up the bot on Discord

1. Create an application in the [Discord Developer Portal](https://discord.com/developers/applications) and open its **Bot** page.
2. Click **Reset Token** and copy the token. Treat it like a password.
3. On the same page, turn on **Message Content Intent**. Without it the bot can't read commands.
4. Invite the bot to your server: on the **OAuth2** page, under **OAuth2 URL Generator**, tick the `bot` scope, then these permissions:
   - View Channels, Send Messages, Add Reactions, Read Message History
   - Connect, Speak

   Open the generated URL and pick your server.

## Run with Docker (recommended for hosting)

The image includes FFmpeg and Deno, and updates yt-dlp every time the container starts.

```sh
git clone https://github.com/Flug0/DiscordMusicBot.git
cd DiscordMusicBot
cp .env.example .env    # then put your token in .env
docker compose up -d --build
```

- **Logs:** `docker compose logs -f`
- **Update the bot:** `git pull`, then `docker compose up -d --build`
- **Stop it:** `docker compose down`

The container restarts on its own after a crash or a reboot.

## Run locally

You need Python 3.10 or newer (tested on 3.12), plus FFmpeg and Deno on your PATH. yt-dlp needs Deno, a JavaScript runtime, for YouTube.

**Windows**

```powershell
winget install Gyan.FFmpeg
winget install DenoLand.Deno
```

Open a new terminal afterwards so both are on your PATH.

**Debian / Ubuntu**

```sh
sudo apt install ffmpeg python3-venv unzip
curl -fsSL https://deno.land/install.sh | sh    # installs to ~/.deno/bin
```

Then, from the project folder:

```sh
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # then put your token in .env
python main.py
```

The bot is ready when the log says `Logged in as <bot name>`.

## Configuration

Settings come from environment variables or from a `.env` file in the project folder. Never commit `.env`; it's already in `.gitignore`.

| Variable | Default | What it does |
|---|---|---|
| `DISCORD_TOKEN` | (required) | The bot token from the Developer Portal. |
| `COMMAND_PREFIX` | `<` | The command prefix. |
| `DEBUG_VOICE` | off | Set to `1` to log voice connection details. This also writes voice encryption keys to the log, so only use it while debugging. |

## Troubleshooting

- **A song won't play or YouTube errors appear:** update yt-dlp with `pip install -U "yt-dlp[default]"` and restart. YouTube changes often, and yt-dlp usually fixes it within days. The Docker image does this on every start.
- **The bot shows as speaking but nobody hears anything:** run `<voiceinfo` while a song plays. If it says `encrypting: False`, Discord's voice encryption isn't working. Check that `davey` is below 0.2 (`pip show davey`); `requirements.txt` pins it, because discord.py 2.7.1 doesn't work with davey 0.2.
- **There's a pause of a few seconds before a song starts:** that's expected. YouTube only releases the audio once its pre-roll ad would have finished. Songs that were queued earlier start right away.
- **Two replies to every command:** another copy of the bot is running with the same token. Stop the other one.

## Project layout

| File | Contents |
|---|---|
| `main.py` | Starts the bot and reads the configuration. |
| `cog.py` | The commands. |
| `player.py` | One player per server: the queue, history, loop, and the loop that plays songs. |
| `audio.py` | Everything that talks to yt-dlp and FFmpeg. |
