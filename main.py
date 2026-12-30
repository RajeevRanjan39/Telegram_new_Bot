"""CLI entry point for the AI News Scraping Telegram Bot.

Usage:
    python main.py                  # Run Telegram bot + daily scheduler
    python main.py --dry-run        # Test scrape, dedup & format (no token needed)
    python main.py --test-scrape    # Print live Google News RSS headlines only
    python main.py --send-now       # Send one digest right now and exit
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import logging
import sys

from config import Settings, resolve_topic
from formatter import format_plain_preview
from news_scraper import fetch_news
from storage import Storage
from summarizer import summarize_articles


def configure_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="AI News Scraping Telegram Bot (Google News RSS + Deduplication + Daily Schedule)"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Run scrape + dedup + summarize + format preview without a Telegram token.",
    )
    mode.add_argument(
        "--test-scrape",
        action="store_true",
        help="Fetch and display live Google News RSS headlines without modifying the database.",
    )
    mode.add_argument(
        "--send-now",
        action="store_true",
        help="Send a digest immediately to subscribers (or --chat-id / DEFAULT_CHAT_ID) and exit.",
    )
    mode.add_argument(
        "--reset-seen",
        action="store_true",
        help="Clear sent article history for --chat-id (default 0 for dry-run chat).",
    )

    parser.add_argument("--topic", type=str, default=None, help="Topic key (ai, genai, ml, llm, robotics, cyber) or custom keyword.")
    parser.add_argument("--count", type=int, default=None, help="Number of headlines to return (default from .env).")
    parser.add_argument("--chat-id", type=int, default=None, help="Target Telegram chat ID for --send-now / --dry-run / --reset-seen.")
    parser.add_argument("--mark-sent", action="store_true", help="With --dry-run, record previewed articles in SQLite to test deduplication.")
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging.")
    return parser.parse_args()


def run_test_scrape(settings: Settings, topic_override: str | None, count_override: int | None) -> int:
    topic_key, topic_label, query = resolve_topic(topic_override or settings.default_topic)
    count = count_override or settings.news_count
    articles = fetch_news(
        query=query,
        topic=topic_key,
        lang=settings.news_lang,
        country=settings.news_country,
        tz=settings.tz,
        min_articles=max(count, 5),
    )
    selected = articles[:count]
    print(f"Fetched {len(articles)} unique article(s) for '{topic_label}'. Showing top {len(selected)}:\n")
    print(
        format_plain_preview(
            selected,
            topic_label=topic_label,
            date_label=dt.datetime.now(settings.tz).strftime("%d %b %Y"),
        )
    )
    return 0


def run_dry_run(
    settings: Settings,
    store: Storage,
    topic_override: str | None,
    count_override: int | None,
    chat_id: int,
    mark_sent: bool,
) -> int:
    topic_key, topic_label, query = resolve_topic(topic_override or settings.default_topic)
    count = count_override or settings.news_count
    articles = fetch_news(
        query=query,
        topic=topic_key,
        lang=settings.news_lang,
        country=settings.news_country,
        tz=settings.tz,
        min_articles=max(count * 2, 10),
    )
    fresh, skipped = store.filter_new_articles(chat_id, articles, limit=count)
    print(f"[DRY RUN] Total fetched: {len(articles)} | Duplicates skipped: {skipped} | Fresh selected: {len(fresh)}\n")
    if not fresh:
        print("No new unseen headlines available for this chat.")
        return 0

    summaries, used_ai = summarize_articles(
        fresh,
        gemini_api_key=settings.gemini_api_key,
        gemini_model=settings.gemini_model,
    )
    print(
        format_plain_preview(
            fresh,
            topic_label=topic_label,
            summaries=summaries,
            used_ai_summary=used_ai,
            date_label=dt.datetime.now(settings.tz).strftime("%d %b %Y"),
        )
    )
    if mark_sent:
        recorded = store.mark_articles_sent(chat_id, fresh)
        store.log_run("dry_run", chat_id, topic_key, len(fresh), skipped)
        print(f"\n[DRY RUN] Marked {recorded} article(s) as sent for chat_id={chat_id}.")
    return 0


def main() -> int:
    # Ensure Unicode characters (like • and …) print safely on Windows consoles.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    args = parse_args()
    configure_logging(verbose=args.verbose)

    needs_token = not (args.dry_run or args.test_scrape or args.reset_seen)
    try:
        settings = Settings.from_env(require_token=needs_token)
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    store = Storage(settings.db_path)

    if args.test_scrape:
        return run_test_scrape(settings, args.topic, args.count)

    if args.reset_seen:
        target_chat = args.chat_id if args.chat_id is not None else 0
        deleted = store.reset_sent_for_chat(target_chat)
        print(f"Cleared {deleted} seen article record(s) for chat_id={target_chat}.")
        return 0

    if args.dry_run:
        target_chat = args.chat_id if args.chat_id is not None else 0
        return run_dry_run(settings, store, args.topic, args.count, target_chat, args.mark_sent)

    # Import Telegram modules only when running live bot / send-now modes.
    from bot import build_application, send_now_once

    if args.send_now:
        totals = asyncio.run(
            send_now_once(
                settings,
                store,
                chat_id=args.chat_id,
                topic=args.topic,
                count=args.count,
            )
        )
        print(f"Send-now finished: {totals}")
        return 0 if totals["errors"] == 0 else 1

    app = build_application(settings, store)
    print(
        f"AI News Bot is running! Daily digest scheduled at "
        f"{settings.daily_send_time_str} ({settings.timezone_name}). Press Ctrl+C to stop."
    )
    app.run_polling(drop_pending_updates=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
