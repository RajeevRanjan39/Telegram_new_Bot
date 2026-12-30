"""Configuration loader and topic definitions for the AI News Telegram Bot."""

from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent

# Predefined topics for the bonus topic-selection feature.
TOPICS: dict[str, dict[str, str]] = {
    "ai": {
        "label": "Artificial Intelligence",
        "query": '"artificial intelligence" OR "AI news"',
    },
    "genai": {
        "label": "Generative AI",
        "query": '"generative AI" OR ChatGPT OR Gemini OR Claude',
    },
    "ml": {
        "label": "Machine Learning",
        "query": '"machine learning" OR "deep learning"',
    },
    "llm": {
        "label": "LLMs & AI Agents",
        "query": '"large language model" OR LLM OR "AI agent"',
    },
    "robotics": {
        "label": "Robotics & AI",
        "query": '"AI robotics" OR "humanoid robot"',
    },
    "cyber": {
        "label": "AI & Cybersecurity",
        "query": '"AI cybersecurity" OR "AI security"',
    },
}


def normalize_topic_key(raw: str) -> str:
    """Normalize a user-provided topic key or custom keyword."""
    cleaned = " ".join((raw or "").strip().split())
    if not cleaned:
        return "ai"
    lowered = cleaned.lower()
    if lowered in TOPICS:
        return lowered
    # Match against topic labels too (e.g., "generative ai" -> "genai").
    for key, info in TOPICS.items():
        if lowered == info["label"].lower():
            return key
    return lowered[:60]


def resolve_topic(topic_key: str) -> tuple[str, str, str]:
    """Return (canonical_key, display_label, google_news_query)."""
    key = normalize_topic_key(topic_key)
    if key in TOPICS:
        info = TOPICS[key]
        return key, info["label"], info["query"]
    label = key.title()
    return key, label, f'"{key}"'


def parse_send_time(time_str: str, timezone_name: str) -> tuple[dt.time, ZoneInfo]:
    """Parse HH:MM 24-hour time string and IANA timezone name."""
    raw = (time_str or "09:00").strip()
    parts = raw.split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid DAILY_SEND_TIME '{raw}'. Expected HH:MM (24-hour format).")
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except ValueError as exc:
        raise ValueError(f"Invalid DAILY_SEND_TIME '{raw}'. Hour and minute must be integers.") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Invalid DAILY_SEND_TIME '{raw}'. Hour must be 0-23 and minute 0-59.")

    try:
        tz = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(
            f"Unknown TIMEZONE '{timezone_name}'. Use an IANA name like 'Asia/Kolkata' or 'UTC'."
        ) from exc

    return dt.time(hour=hour, minute=minute, tzinfo=tz), tz


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str
    default_chat_id: int | None
    news_count: int
    default_topic: str
    news_lang: str
    news_country: str
    daily_send_time_str: str
    daily_send_time: dt.time
    timezone_name: str
    tz: ZoneInfo
    gemini_api_key: str
    gemini_model: str
    db_path: Path

    @classmethod
    def from_env(cls, env_path: Path | None = None, require_token: bool = True) -> "Settings":
        load_dotenv(dotenv_path=env_path or (BASE_DIR / ".env"), override=False)

        token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        if require_token and (not token or token == "your_telegram_bot_token_here"):
            raise ValueError(
                "TELEGRAM_BOT_TOKEN is missing or still set to the placeholder in .env. "
                "Create a bot with @BotFather and put your token in .env."
            )

        raw_chat_id = os.getenv("DEFAULT_CHAT_ID", "").strip()
        default_chat_id: int | None = None
        if raw_chat_id:
            try:
                default_chat_id = int(raw_chat_id)
            except ValueError as exc:
                raise ValueError(
                    f"DEFAULT_CHAT_ID must be a numeric Telegram chat ID, got '{raw_chat_id}'."
                ) from exc

        raw_count = os.getenv("NEWS_COUNT", "5").strip()
        try:
            news_count = max(1, min(20, int(raw_count)))
        except ValueError as exc:
            raise ValueError(f"NEWS_COUNT must be an integer, got '{raw_count}'.") from exc

        default_topic = normalize_topic_key(os.getenv("DEFAULT_TOPIC", "ai"))
        news_lang = os.getenv("NEWS_LANG", "en-IN").strip() or "en-IN"
        news_country = os.getenv("NEWS_COUNTRY", "IN").strip().upper() or "IN"
        time_str = os.getenv("DAILY_SEND_TIME", "09:00").strip() or "09:00"
        tz_name = os.getenv("TIMEZONE", "Asia/Kolkata").strip() or "Asia/Kolkata"
        send_time, tz = parse_send_time(time_str, tz_name)

        gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
        gemini_model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"

        raw_db_path = os.getenv("DB_PATH", "data/news_bot.db").strip() or "data/news_bot.db"
        db_path = Path(raw_db_path)
        if not db_path.is_absolute():
            db_path = BASE_DIR / db_path

        return cls(
            telegram_bot_token=token,
            default_chat_id=default_chat_id,
            news_count=news_count,
            default_topic=default_topic,
            news_lang=news_lang,
            news_country=news_country,
            daily_send_time_str=time_str,
            daily_send_time=send_time,
            timezone_name=tz_name,
            tz=tz,
            gemini_api_key=gemini_api_key,
            gemini_model=gemini_model,
            db_path=db_path,
        )
