# AI News Scraping Telegram Bot

A Python Telegram bot that automatically fetches the latest AI news from **Google News RSS**, removes duplicates persistently using **SQLite**, optionally generates concise AI summaries via **Gemini**, supports **topic selection**, and delivers at least **5 fresh headlines with links** every day at a fixed scheduled time.

## Features

- **Google News RSS Scraping** (`news_scraper.py`): Parses live RSS feeds with clean title/source separation, HTML snippet cleaning, timestamp conversion, and newest-first sorting.
- **Persistent Duplicate Removal** (`storage.py`): Stores SHA-256 hashes of both normalized URLs and normalized headlines per chat in SQLite (`data/news_bot.db`), preventing repeat articles even across restarts and multiple news outlets.
- **Daily Automation** (`bot.py`): Uses `python-telegram-bot`'s built-in `JobQueue` (APScheduler) to send digests automatically once a day at `DAILY_SEND_TIME` (`TIMEZONE`). Also provides `--send-now` for Windows Task Scheduler / cron.
- **Safe Telegram Delivery** (`formatter.py`): Escapes untrusted RSS HTML safely, sends clickable headline links, disables noisy link previews, and automatically chunks messages longer than Telegram's 4096-character limit.
- **Bonus — Topic Selection**: Users can switch between preset AI topics (`Artificial Intelligence`, `Generative AI`, `Machine Learning`, `LLMs & AI Agents`, `Robotics & AI`, `AI & Cybersecurity`) via inline buttons (`/topic`) or enter any custom keyword (`/topic quantum AI`).
- **Bonus — Optional AI Summary**: Set `GEMINI_API_KEY` in `.env` for 1-sentence AI summaries via the Gemini REST API. If omitted, the bot cleanly falls back to the stripped RSS snippet.
- **Secret Safety**: All tokens and keys live in `.env` (gitignored). Source code contains **zero** hardcoded API keys.

## Project Structure

```text
.
├── main.py             # CLI entry point (bot mode, --dry-run, --test-scrape, --send-now)
├── bot.py              # Telegram command handlers, topic buttons, daily JobQueue scheduler
├── config.py           # .env loader, validation, and topic definitions
├── news_scraper.py     # Google News RSS fetcher, XML parser, and normalizers
├── storage.py          # SQLite persistence for deduplication, subscribers, and run logs
├── summarizer.py       # Optional Gemini REST API summarizer with RSS snippet fallback
├── formatter.py        # Safe Telegram HTML formatter and message chunker
├── test_bot.py         # Automated unit & integration tests (unittest)
├── requirements.txt    # Python dependencies
├── .env.example        # Safe configuration template (no real keys)
├── .gitignore          # Excludes .env, data/, *.db, __pycache__/
└── REPORT.md           # 2-3 page assignment report with workflow diagram and setup steps
```

## Quick Setup

### 1. Install Dependencies
```powershell
pip install -r requirements.txt
```

### 2. Create a Telegram Bot via BotFather
1. Open Telegram and search for **`@BotFather`**.
2. Send `/newbot`.
3. Choose a display name (e.g., `My AI News Bot`).
4. Choose a unique username ending in `bot` (e.g., `my_ai_news_demo_bot`).
5. Copy the **HTTP API token** BotFather gives you.

### 3. Configure `.env`
Copy `.env.example` to `.env`:
```powershell
Copy-Item .env.example .env
```
Open `.env` and paste your token:
```env
TELEGRAM_BOT_TOKEN=1234567890:ABCdefGHIjklMNOpqrSTUvwxYZ
NEWS_COUNT=5
DEFAULT_TOPIC=ai
DAILY_SEND_TIME=09:00
TIMEZONE=Asia/Kolkata
# Optional bonus: add a Gemini API key for AI summaries
GEMINI_API_KEY=
```

### 4. Test Without Sending (Dry Run)
```powershell
python main.py --test-scrape
python main.py --dry-run
```
To test duplicate removal locally without a bot token:
```powershell
python main.py --dry-run --mark-sent
python main.py --dry-run
python main.py --reset-seen
```

### 5. Run Automated Tests
```powershell
python -m unittest test_bot.py -v
```

### 6. Start the Bot
```powershell
python main.py
```
Then open your bot in Telegram and send `/start` to subscribe, `/news` to fetch 5 fresh headlines immediately, and `/topic` to pick a topic!

## Bot Commands

| Command | Description |
| --- | --- |
| `/start` | Subscribe to the daily digest and view schedule details |
| `/news` | Fetch and send fresh headlines right now (duplicates skipped) |
| `/topic` | Pick an AI topic with inline buttons or `/topic <keyword>` |
| `/subscribe` | Enable automatic daily news delivery |
| `/unsubscribe` | Pause automatic daily news delivery |
| `/status` | View active topic, schedule, summary mode, and delivered count |
| `/help` | Show command summary |

## Windows Task Scheduler (Alternative Daily Runner)
If you do not want to keep `python main.py` running continuously:
1. Open **Task Scheduler** → **Create Basic Task…**
2. Set Trigger to **Daily** at your preferred time (e.g., `09:00`).
3. Set Action to **Start a program**:
   - Program: path to `python.exe` (find with `(Get-Command python).Source`)
   - Arguments: `main.py --send-now`
   - Start in: `c:\Users\rajee\OneDrive\Desktop\In\2`

## Submission Checklist (Assignment 2)
- [ ] Verify `.env` and `data/` are **not** included in your ZIP or GitHub repo.
- [ ] Export `REPORT.md` (e.g., to PDF via VS Code / browser print) if your instructor requires PDF/DOCX.
- [ ] Capture screenshots (or a 2–3 min demo video):
  1. BotFather bot creation confirmation (blur/redact the token!).
  2. Terminal running `python main.py --dry-run` or `python -m unittest test_bot.py -v`.
  3. Telegram chat showing `/start`, `/news` with 5+ headlines and clickable links.
  4. Duplicate prevention proof (running `/news` again or showing skipped count).
  5. `/topic` inline keyboard selection and `/status` showing the daily schedule.
