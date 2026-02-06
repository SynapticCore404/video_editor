# Video Editor Telegram Bot (aiogram)

Telegram bot that can:

- Remove audio from a video
- Add music to a selected segment of the video
- Convert video to Telegram round video note
- Trim video by time range

## Requirements

- Python 3.12+ (recommended)
- FFmpeg + FFprobe available in PATH

## Setup

1. Create `.env` file (or copy from `.env.example`):

```env
BOT_TOKEN=YOUR_TELEGRAM_BOT_TOKEN
```

2. Create virtual environment and install dependencies:

```bash
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

3. Run bot:

```bash
.venv\Scripts\python.exe bot.py
```

## Usage

1. Send a video to the bot
2. Choose an option:
   - Mute
   - Add music (send audio, then time range like `0:10 0:40`)
   - Video note
   - Trim (time range like `0:10 0:30`)

## Notes

- Bot uses FFmpeg via subprocess.
- Do not commit your `.env` with real token to GitHub.
