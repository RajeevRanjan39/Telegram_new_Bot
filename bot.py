"""Telegram bot handlers, daily scheduler, and delivery service."""

from __future__ import annotations

import asyncio
import datetime as dt
import html
import logging
from collections import defaultdict

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import Forbidden, TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

from config import TOPICS, Settings, normalize_topic_key, resolve_topic
from formatter import format_news_messages
from news_scraper import Article, fetch_news
from storage import Storage
from summarizer import summarize_articles

logger = logging.getLogger(__name__)


def build_topic_keyboard(current_topic: str) -> InlineKeyboardMarkup:
    """Build an inline keyboard letting users pick a news topic."""
    buttons: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for key, info in TOPICS.items():
        prefix = "✓ " if key == current_topic else ""
        row.append(InlineKeyboardButton(f"{prefix}{info['label']}", callback_data=f"topic:{key}"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    return InlineKeyboardMarkup(buttons)


def _today_label(settings: Settings) -> str:
    return dt.datetime.now(settings.tz).strftime("%d %b %Y")


async def deliver_digest_to_chat(
    bot: Bot,
    store: Storage,
    settings: Settings,
    chat_id: int,
    topic_key: str,
    run_type: str = "manual",
    count: int | None = None,
    prefetched_articles: list[Article] | None = None,
) -> tuple[int, int]:
    """Fetch (or reuse), deduplicate, summarize, and send a digest to one chat.

    Returns (sent_count, skipped_duplicates).
    Marks articles as sent ONLY after all Telegram messages succeed.
    """
    canonical_key, topic_label, query = resolve_topic(topic_key)
    limit = count if count is not None else settings.news_count

    if prefetched_articles is None:
        articles = await asyncio.to_thread(
            fetch_news,
            query,
            canonical_key,
            settings.news_lang,
            settings.news_country,
            settings.tz,
            15,
            "1d",
            "7d",
            max(limit * 2, 10),
        )
    else:
        articles = prefetched_articles

    fresh, skipped = store.filter_new_articles(chat_id, articles, limit=limit)
    if not fresh:
        store.log_run(run_type, chat_id, canonical_key, 0, skipped)
        return 0, skipped

    summaries, used_ai = await asyncio.to_thread(
        summarize_articles,
        fresh,
        settings.gemini_api_key,
        settings.gemini_model,
    )

    heading = "Daily AI News Digest" if run_type == "scheduled" else "Latest AI News"
    messages = format_news_messages(
        fresh,
        topic_label=topic_label,
        summaries=summaries,
        used_ai_summary=used_ai,
        heading=heading,
        date_label=_today_label(settings),
    )

    for text in messages:
        await bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )

    store.mark_articles_sent(chat_id, fresh)
    store.log_run(run_type, chat_id, canonical_key, len(fresh), skipped)
    return len(fresh), skipped


# --- Telegram command handlers ---

async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.effective_message:
        return
    settings: Settings = context.bot_data["settings"]
    store: Storage = context.bot_data["store"]

    chat_id = update.effective_chat.id
    sub = store.upsert_subscriber(chat_id, subscribed=True, default_topic=settings.default_topic)
    _, topic_label, _ = resolve_topic(sub["topic"])

    welcome = (
        f"<b>Welcome to the AI News Scraping Bot!</b>\n\n"
        f"You are now subscribed to the daily digest.\n"
        f"• <b>Schedule:</b> Every day at {html.escape(settings.daily_send_time_str)} "
        f"({html.escape(settings.timezone_name)})\n"
        f"• <b>Topic:</b> {html.escape(topic_label)}\n"
        f"• <b>Headlines per digest:</b> {settings.news_count}\n\n"
        f"<b>Commands:</b>\n"
        f"/news — Get latest fresh headlines right now\n"
        f"/topic — Choose a topic (or /topic &lt;keyword&gt;)\n"
        f"/subscribe — Enable daily automatic news\n"
        f"/unsubscribe — Pause daily automatic news\n"
        f"/status — View your settings and stats\n"
        f"/help — Show this help message"
    )
    await update.effective_message.reply_text(welcome, parse_mode=ParseMode.HTML)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_message:
        return
    text = (
        "<b>Available Commands</b>\n"
        "/start — Subscribe and show welcome info\n"
        "/news — Fetch at least 5 fresh headlines immediately\n"
        "/topic — Pick from preset AI topics via buttons\n"
        "/topic &lt;keyword&gt; — Track a custom keyword (e.g., <code>/topic quantum AI</code>)\n"
        "/subscribe — Resume daily automated delivery\n"
        "/unsubscribe — Pause daily automated delivery\n"
        "/status — Show topic, schedule, and duplicate-filter stats"
    )
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)


async def news_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.effective_message:
        return
    settings: Settings = context.bot_data["settings"]
    store: Storage = context.bot_data["store"]

    chat_id = update.effective_chat.id
    sub = store.get_subscriber(chat_id) or store.upsert_subscriber(
        chat_id, default_topic=settings.default_topic
    )
    topic_key = sub["topic"]
    _, topic_label, _ = resolve_topic(topic_key)

    await update.effective_message.reply_text(
        f"Fetching latest <b>{html.escape(topic_label)}</b> headlines from Google News…",
        parse_mode=ParseMode.HTML,
    )

    try:
        sent_count, skipped = await deliver_digest_to_chat(
            context.bot,
            store,
            settings,
            chat_id=chat_id,
            topic_key=topic_key,
            run_type="manual",
        )
    except Exception as exc:
        logger.exception("Error delivering /news to chat %s", chat_id)
        await update.effective_message.reply_text(
            f"Sorry, I could not fetch Google News right now: {html.escape(str(exc))}",
            parse_mode=ParseMode.HTML,
        )
        return

    if sent_count == 0:
        await update.effective_message.reply_text(
            f"No new <b>{html.escape(topic_label)}</b> headlines right now "
            f"({skipped} duplicate(s) skipped so you never see the same news twice).\n"
            f"Try another topic with /topic or check back later!",
            parse_mode=ParseMode.HTML,
        )


async def topic_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.effective_message:
        return
    settings: Settings = context.bot_data["settings"]
    store: Storage = context.bot_data["store"]
    chat_id = update.effective_chat.id

    if context.args:
        raw_topic = " ".join(context.args)
        canonical_key, topic_label, _ = resolve_topic(raw_topic)
        store.set_topic(chat_id, canonical_key, default_topic=settings.default_topic)
        await update.effective_message.reply_text(
            f"Topic updated to <b>{html.escape(topic_label)}</b>.\n"
            f"Use /news to fetch fresh headlines for this topic.",
            parse_mode=ParseMode.HTML,
        )
        return

    sub = store.get_subscriber(chat_id) or store.upsert_subscriber(
        chat_id, default_topic=settings.default_topic
    )
    current_key = normalize_topic_key(sub["topic"])
    _, current_label, _ = resolve_topic(current_key)
    await update.effective_message.reply_text(
        f"Current topic: <b>{html.escape(current_label)}</b>\n\n"
        f"Tap a button below to switch, or send a custom keyword like:\n"
        f"<code>/topic computer vision</code>",
        parse_mode=ParseMode.HTML,
        reply_markup=build_topic_keyboard(current_key),
    )


async def topic_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data or not query.data.startswith("topic:"):
        return
    await query.answer()

    settings: Settings = context.bot_data["settings"]
    store: Storage = context.bot_data["store"]
    chat_id = query.message.chat_id if query.message else None
    if chat_id is None:
        return

    chosen_key = query.data.split(":", 1)[1]
    canonical_key, topic_label, _ = resolve_topic(chosen_key)
    store.set_topic(chat_id, canonical_key, default_topic=settings.default_topic)

    await query.edit_message_text(
        f"Topic updated to <b>{html.escape(topic_label)}</b>.\n"
        f"Use /news to fetch fresh stories now, or wait for your daily digest at "
        f"{html.escape(settings.daily_send_time_str)} ({html.escape(settings.timezone_name)}).",
        parse_mode=ParseMode.HTML,
        reply_markup=build_topic_keyboard(canonical_key),
    )


async def subscribe_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.effective_message:
        return
    settings: Settings = context.bot_data["settings"]
    store: Storage = context.bot_data["store"]
    chat_id = update.effective_chat.id

    store.set_subscribed(chat_id, True, default_topic=settings.default_topic)
    await update.effective_message.reply_text(
        f"Daily digest <b>enabled</b>! You will receive fresh news every day at "
        f"{html.escape(settings.daily_send_time_str)} ({html.escape(settings.timezone_name)}).",
        parse_mode=ParseMode.HTML,
    )


async def unsubscribe_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.effective_message:
        return
    settings: Settings = context.bot_data["settings"]
    store: Storage = context.bot_data["store"]
    chat_id = update.effective_chat.id

    store.set_subscribed(chat_id, False, default_topic=settings.default_topic)
    await update.effective_message.reply_text(
        "Daily digest <b>paused</b>. You can still use /news anytime or re-enable with /subscribe.",
        parse_mode=ParseMode.HTML,
    )


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.effective_message:
        return
    settings: Settings = context.bot_data["settings"]
    store: Storage = context.bot_data["store"]
    chat_id = update.effective_chat.id

    sub = store.get_subscriber(chat_id) or store.upsert_subscriber(
        chat_id, default_topic=settings.default_topic
    )
    _, topic_label, _ = resolve_topic(sub["topic"])
    stats = store.get_stats(chat_id=chat_id)
    summary_mode = (
        f"Gemini AI ({settings.gemini_model})"
        if settings.gemini_api_key
        else "Google News RSS snippet"
    )
    sub_state = "Active" if sub["subscribed"] else "Paused"

    text = (
        f"<b>Bot Status</b>\n"
        f"• <b>Subscription:</b> {sub_state}\n"
        f"• <b>Topic:</b> {html.escape(topic_label)}\n"
        f"• <b>Daily Schedule:</b> {html.escape(settings.daily_send_time_str)} "
        f"({html.escape(settings.timezone_name)})\n"
        f"• <b>Headlines per Digest:</b> {settings.news_count}\n"
        f"• <b>Unique Articles Delivered:</b> {stats['sent_articles']}\n"
        f"• <b>Summaries:</b> {html.escape(summary_mode)}\n"
        f"• <b>Last Run (UTC):</b> {html.escape(stats['last_run_at'] or 'Never')}"
    )
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)


# --- Daily scheduled job & one-shot delivery ---

async def run_broadcast(
    bot: Bot,
    store: Storage,
    settings: Settings,
    run_type: str = "scheduled",
    override_chat_id: int | None = None,
    override_topic: str | None = None,
    override_count: int | None = None,
) -> dict[str, int]:
    """Send daily digests to target subscribers, fetching each topic only once."""
    if override_chat_id is not None:
        sub = store.get_subscriber(override_chat_id)
        topic = override_topic or (sub["topic"] if sub else settings.default_topic)
        targets = [{"chat_id": override_chat_id, "topic": topic}]
    else:
        targets = store.get_active_subscribers()
        if not targets and settings.default_chat_id is not None:
            targets = [
                {
                    "chat_id": settings.default_chat_id,
                    "topic": override_topic or settings.default_topic,
                }
            ]
        elif override_topic:
            targets = [{"chat_id": t["chat_id"], "topic": override_topic} for t in targets]

    if not targets:
        logger.info("No active subscribers to deliver %s digest to.", run_type)
        return {"chats": 0, "sent": 0, "skipped": 0, "errors": 0}

    by_topic: dict[str, list[int]] = defaultdict(list)
    for target in targets:
        key, _, _ = resolve_topic(target["topic"])
        by_topic[key].append(target["chat_id"])

    limit = override_count if override_count is not None else settings.news_count
    totals = {"chats": 0, "sent": 0, "skipped": 0, "errors": 0}

    for topic_key, chat_ids in by_topic.items():
        canonical_key, _, query = resolve_topic(topic_key)
        try:
            articles = await asyncio.to_thread(
                fetch_news,
                query,
                canonical_key,
                settings.news_lang,
                settings.news_country,
                settings.tz,
                15,
                "1d",
                "7d",
                max(limit * 2, 10),
            )
        except Exception:
            logger.exception("Failed to fetch Google News RSS for topic '%s'", canonical_key)
            totals["errors"] += len(chat_ids)
            continue

        for chat_id in chat_ids:
            try:
                sent_count, skipped = await deliver_digest_to_chat(
                    bot,
                    store,
                    settings,
                    chat_id=chat_id,
                    topic_key=canonical_key,
                    run_type=run_type,
                    count=limit,
                    prefetched_articles=articles,
                )
                totals["chats"] += 1
                totals["sent"] += sent_count
                totals["skipped"] += skipped
                logger.info(
                    "Delivered %d fresh article(s) to chat %s (topic=%s, skipped=%d)",
                    sent_count,
                    chat_id,
                    canonical_key,
                    skipped,
                )
            except Forbidden:
                logger.warning("Chat %s blocked the bot; pausing subscription.", chat_id)
                store.set_subscribed(chat_id, False, default_topic=settings.default_topic)
                totals["errors"] += 1
            except TelegramError as exc:
                logger.warning("Telegram error sending to chat %s: %s", chat_id, exc)
                totals["errors"] += 1

    return totals


async def daily_digest_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """APScheduler callback executed once daily at DAILY_SEND_TIME."""
    settings: Settings = context.bot_data["settings"]
    store: Storage = context.bot_data["store"]
    logger.info("Running scheduled daily AI news digest job...")
    totals = await run_broadcast(context.bot, store, settings, run_type="scheduled")
    logger.info("Daily job finished: %s", totals)


def build_application(settings: Settings, store: Storage) -> Application:
    """Construct and configure the Telegram Application and daily JobQueue."""
    app = ApplicationBuilder().token(settings.telegram_bot_token).build()
    app.bot_data["settings"] = settings
    app.bot_data["store"] = store

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("news", news_command))
    app.add_handler(CommandHandler("topic", topic_command))
    app.add_handler(CallbackQueryHandler(topic_callback, pattern=r"^topic:"))
    app.add_handler(CommandHandler("subscribe", subscribe_command))
    app.add_handler(CommandHandler("unsubscribe", unsubscribe_command))
    app.add_handler(CommandHandler("status", status_command))

    if app.job_queue is None:
        raise RuntimeError(
            "JobQueue is not available. Install dependencies with: "
            'pip install "python-telegram-bot[job-queue]"'
        )
    app.job_queue.run_daily(
        daily_digest_job,
        time=settings.daily_send_time,
        name="daily_ai_news_digest",
    )
    logger.info(
        "Scheduled daily digest at %s (%s)",
        settings.daily_send_time_str,
        settings.timezone_name,
    )
    return app


async def send_now_once(
    settings: Settings,
    store: Storage,
    chat_id: int | None = None,
    topic: str | None = None,
    count: int | None = None,
) -> dict[str, int]:
    """Send a digest once immediately using the Bot API (for CLI/Task Scheduler)."""
    async with Bot(token=settings.telegram_bot_token) as bot:
        return await run_broadcast(
            bot,
            store,
            settings,
            run_type="cli",
            override_chat_id=chat_id,
            override_topic=topic,
            override_count=count,
        )
