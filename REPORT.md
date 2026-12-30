# Assignment 2 Report: AI News Scraping Telegram Bot

**Course / Assignment:** Assignment 2 — AI News Scraping Telegram Bot (100 Marks)  
**Technology Stack:** Python 3, Google News RSS, SQLite, `python-telegram-bot` (JobQueue / APScheduler), BeautifulSoup, Optional Gemini REST API

---

## 1. Objective & Overview

The objective of this project is to build an automated Python pipeline that collects recent Artificial Intelligence (AI) news from Google News every day, removes duplicate stories persistently, and delivers at least **5 fresh headlines with clickable links** to users through a Telegram bot at a fixed scheduled time.

The system fulfills all five core requirements plus both optional bonus features:

| Assignment Requirement | Marks | Implementation |
| --- | --- | --- |
| News collection from Google News RSS | 30 | `news_scraper.py` fetches live Google News RSS feeds, parses XML, strips HTML, separates source names, and sorts newest-first. |
| Telegram delivery (≥ 5 headlines + links) | 25 | `bot.py` & `formatter.py` send safe HTML messages with clickable links, metadata, and chunking below Telegram's 4096-character limit. |
| Daily automation at a fixed time | 20 | `bot.py` schedules a daily `JobQueue` job (`DAILY_SEND_TIME` + `TIMEZONE`), plus a `--send-now` CLI flag for Windows Task Scheduler / cron. |
| Duplicate removal | 10 | `storage.py` stores SHA-256 hashes of both normalized URLs and normalized headlines per chat in SQLite, preventing repeats across runs and restarts. |
| Report, diagram, and demo | 15 | This report (`REPORT.md`), setup guide (`README.md`), unit tests (`test_bot.py`), and screenshot/demo guide. |
| **Bonus:** Short AI summary | Optional | `summarizer.py` calls the Gemini REST API when `GEMINI_API_KEY` is configured and falls back cleanly to the stripped RSS snippet otherwise. |
| **Bonus:** Topic selection | Optional | `/topic` provides interactive inline buttons for 6 AI subtopics plus custom keyword support (e.g., `/topic quantum AI`). |

---

## 2. System Workflow Diagram

```mermaid
flowchart TD
    A["Trigger: Daily Schedule (JobQueue) or /news Command"] --> B["Load Active Subscribers & Topics from SQLite"]
    B --> C["Group Subscribers by Topic"]
    C --> D["Fetch Google News RSS Feed (news_scraper.py)"]
    D --> E["Parse XML, Strip HTML, Split Title & Source, Sort Newest First"]
    E --> F["Intra-Feed Deduplication (Normalized URL & Title Hash)"]
    F --> G["SQLite Duplicate Check per Chat (storage.py)"]
    G --> H{"At least 1 fresh article?"}
    H -- "No" --> I["Log Run & Notify User (Manual /news) — No Repeats Sent"]
    H -- "Yes" --> J["Select Top N Headlines (default: 5)"]
    J --> K{"GEMINI_API_KEY configured?"}
    K -- "Yes" --> L["Generate 1-Sentence AI Summaries via Gemini REST API"]
    K -- "No" --> M["Use Cleaned RSS Snippet Fallback"]
    L --> N["Escape HTML & Chunk Messages (< 3900 chars)"]
    M --> N
    N --> O["Send Digest via Telegram Bot API"]
    O --> P{"Delivery Succeeded?"}
    P -- "Yes" --> Q["Record URL & Title Hashes in SQLite + Log Run"]
    P -- "No" --> R["Log Error — Do Not Mark Sent (Safe Retry)"]
```

---

## 3. Architecture & Module Design

1. **`config.py`** — Loads environment variables from `.env` using `python-dotenv`, validates schedule time (`HH:MM`) and IANA timezone (`tzdata`), prevents startup if `TELEGRAM_BOT_TOKEN` is missing in live mode, and defines preset AI topics.
2. **`news_scraper.py`** — Builds localized Google News RSS search URLs (default window `1d`, expanding to `7d` if fewer than the required headlines are returned). Parses RSS 2.0 XML using Python's built-in `xml.etree.ElementTree`, separates trailing ` - Source` suffixes, strips redundant HTML tags with BeautifulSoup, normalizes URLs (removing tracking parameters like `utm_*` and `oc`), and computes SHA-256 hashes for both URL and normalized headline.
3. **`storage.py`** — Lightweight SQLite database (`data/news_bot.db`) with three tables:
   - `subscribers(chat_id, topic, subscribed, created_at, updated_at)`
   - `sent_articles(id, chat_id, url_hash, title_hash, title, url, source, topic, sent_at)` with unique constraints on `(chat_id, url_hash)` and `(chat_id, title_hash)`
   - `run_logs(id, run_type, chat_id, topic, sent_count, skipped_duplicates, created_at)`
   Articles are marked as sent **only after** Telegram confirms delivery, so transient network failures never drop unseen stories.
4. **`summarizer.py`** — Supports optional AI summarization via a single batched Gemini REST API request (passing the API key in the `x-goog-api-key` header rather than the URL). If no key is provided or the API fails, it falls back cleanly to the trimmed RSS snippet.
5. **`formatter.py`** — Produces properly escaped Telegram HTML messages with numbered clickable headlines, publication timestamps, and source labels. Automatically splits long digests into multiple messages to stay safely below Telegram's 4096-character limit.
6. **`bot.py`** — Registers Telegram command handlers (`/start`, `/help`, `/news`, `/topic`, `/subscribe`, `/unsubscribe`, `/status`), inline keyboard callbacks for topic selection, and the daily `JobQueue` task. When broadcasting to multiple users, each topic's RSS feed is fetched only once and then filtered independently per chat. If a user blocks the bot (`Forbidden`), their subscription is paused automatically.
7. **`main.py`** — CLI entry point supporting four modes: live polling (`python main.py`), offline preview (`--dry-run` and `--mark-sent`), live feed check (`--test-scrape`), and one-shot delivery (`--send-now`).

---

## 4. Duplicate Prevention Strategy

Two separate deduplication checks ensure the same story is never delivered twice:

- **Within a single feed fetch:** Google News often aggregates identical headlines from multiple outlets (e.g., `"Headline - TechCrunch"` and `"Headline - The Verge"`). Stripping the outlet suffix, lowercasing, removing punctuation, and checking both `url_hash` and `title_hash` removes intra-feed duplicates immediately.
- **Across runs and restarts:** Before delivery, every candidate article is checked against SQLite for that `chat_id`. If **either** its normalized URL hash (with tracking parameters removed) **or** its normalized headline hash already exists, it is skipped and counted in `skipped_duplicates`.

Per-chat storage guarantees that multiple subscribers can each receive their own 5 fresh headlines while never seeing a story they already received.

---

## 5. Setup & Running Steps

### Step 1: Create a Telegram Bot Using `@BotFather`
1. Open Telegram, search for **`@BotFather`**, and send `/newbot`.
2. Enter a bot name (e.g., `AI News Daily Bot`) and a unique username ending in `bot`.
3. Save the generated HTTP API token securely.

### Step 2: Install Python Dependencies
```powershell
pip install -r requirements.txt
```

### Step 3: Configure Environment Variables (No Hardcoded Secrets)
```powershell
Copy-Item .env.example .env
```
Edit `.env` and set your real `TELEGRAM_BOT_TOKEN`, preferred `DAILY_SEND_TIME` (default `09:00`), `TIMEZONE` (default `Asia/Kolkata`), `NEWS_COUNT` (default `5`), and optional `GEMINI_API_KEY`. The `.gitignore` file excludes `.env` and `data/` so secrets and local databases are never committed or shared.

### Step 4: Verify Scraper & Deduplication Locally
```powershell
python -m unittest test_bot.py -v
python main.py --test-scrape
python main.py --dry-run --mark-sent
python main.py --dry-run
```

### Step 5: Launch the Bot & Daily Scheduler
```powershell
python main.py
```
Open the bot in Telegram and send `/start` to subscribe. Use `/news` to fetch 5 fresh stories on demand, `/topic` to change topics, and `/status` to verify the daily schedule and duplicate-filter statistics.

*(Optional alternative for scheduling)*: Instead of keeping `main.py` running 24/7, schedule `python main.py --send-now` once per day using Windows Task Scheduler or Linux `cron`.

---

## 6. Security & Verification

- **No Secrets in Source Code:** All credentials are loaded at runtime from `.env`; `.env.example` contains only placeholder values.
- **Safe HTML Escaping:** Untrusted RSS titles, sources, URLs, and summaries are escaped via `html.escape()` before sending with `ParseMode.HTML`.
- **Automated Testing:** `test_bot.py` covers config validation, topic resolution, URL/title normalization, RSS parsing, intra-feed deduplication, persistent SQLite deduplication across restarts, per-chat isolation, HTML escaping/chunking, Gemini summarization with error fallback, and transactional delivery (confirming articles are not marked sent when Telegram delivery fails).

---

## 7. Demo & Screenshot Checklist

Before submission, capture the following screenshots (or record a 2–3 minute walkthrough video):
1. `@BotFather` chat confirming bot creation (**redact/blur the API token**).
2. Terminal output of `python -m unittest test_bot.py -v` and `python main.py --dry-run`.
3. Telegram chat showing `/start` subscription message and daily schedule.
4. Telegram chat showing `/news` delivering 5+ clickable AI headlines with links.
5. Telegram proof of duplicate removal (running `/news` again and seeing previously sent items skipped).
6. Bonus: Telegram `/topic` inline keyboard selection and `/status` view.
