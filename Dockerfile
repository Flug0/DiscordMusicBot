FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# yt-dlp needs a JavaScript runtime for YouTube.
COPY --from=denoland/deno:bin-2.9.8 /deno /usr/local/bin/deno

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./

ENV PYTHONUNBUFFERED=1
# YouTube changes often and yt-dlp follows quickly, so update it on every start.
# If the update fails (no network, PyPI down) the bot starts with the installed version.
CMD ["sh", "-c", "pip install --no-cache-dir -q -U 'yt-dlp[default]' || true; exec python main.py"]
