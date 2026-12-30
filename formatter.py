"""Telegram HTML message formatting with safe escaping and length chunking."""

from __future__ import annotations

import html
from typing import Sequence

from news_scraper import Article

# Leave a small buffer under Telegram's 4096-character limit.
TELEGRAM_SAFE_LIMIT = 3900


def format_article_block(index: int, article: Article, summary: str = "") -> str:
    """Format a single article as safe Telegram HTML."""
    safe_title = html.escape(article.title)
    safe_url = html.escape(article.url, quote=True)
    lines = [f'{index}. <b><a href="{safe_url}">{safe_title}</a></b>']

    meta_parts = []
    if article.source:
        meta_parts.append(html.escape(article.source))
    if article.published_display:
        meta_parts.append(html.escape(article.published_display))
    if meta_parts:
        lines.append(f"   <i>{' • '.join(meta_parts)}</i>")

    clean_summary = (summary or "").strip()
    if clean_summary:
        lines.append(f"   {html.escape(clean_summary)}")

    return "\n".join(lines)


def format_news_messages(
    articles: Sequence[Article],
    topic_label: str,
    summaries: Sequence[str] | None = None,
    used_ai_summary: bool = False,
    heading: str = "Daily AI News Digest",
    date_label: str = "",
    max_length: int = TELEGRAM_SAFE_LIMIT,
) -> list[str]:
    """Build one or more Telegram HTML messages respecting the character limit."""
    if not articles:
        return []

    safe_heading = html.escape(heading)
    safe_topic = html.escape(topic_label)
    header_lines = [f"<b>{safe_heading}</b>"]
    sub_parts = [f"Topic: <b>{safe_topic}</b>"]
    if date_label:
        sub_parts.append(html.escape(date_label))
    header_lines.append(" | ".join(sub_parts))
    header = "\n".join(header_lines) + "\n"

    footer = (
        "\n<i>AI summaries powered by Gemini.</i>"
        if used_ai_summary
        else "\n<i>Use /topic to change topic or /news for more updates.</i>"
    )

    blocks = []
    for idx, article in enumerate(articles, start=1):
        summary = summaries[idx - 1] if summaries and idx - 1 < len(summaries) else article.snippet
        blocks.append(format_article_block(idx, article, summary=summary))

    messages: list[str] = []
    current = header
    for block in blocks:
        candidate = f"{current}\n{block}\n"
        if len(candidate) > max_length and current != header:
            messages.append(current.rstrip())
            current = f"<b>{safe_heading} (cont.)</b>\n\n{block}\n"
        else:
            current = candidate

    if len(current) + len(footer) <= max_length:
        current = f"{current}{footer}"
        messages.append(current.rstrip())
    else:
        messages.append(current.rstrip())
        messages.append(footer.strip())

    return messages


def format_plain_preview(
    articles: Sequence[Article],
    topic_label: str,
    summaries: Sequence[str] | None = None,
    used_ai_summary: bool = False,
    date_label: str = "",
) -> str:
    """Format a readable console preview for --dry-run mode."""
    lines = [
        f"=== Daily AI News Digest | Topic: {topic_label}"
        + (f" | {date_label}" if date_label else "")
        + " ===",
    ]
    if used_ai_summary:
        lines.append("(Summaries: Gemini AI)")
    lines.append("")
    for idx, art in enumerate(articles, start=1):
        summary = summaries[idx - 1] if summaries and idx - 1 < len(summaries) else art.snippet
        lines.append(f"{idx}. {art.title}")
        meta = " | ".join(p for p in [art.source, art.published_display] if p)
        if meta:
            lines.append(f"   {meta}")
        lines.append(f"   Link: {art.url}")
        if summary:
            lines.append(f"   Summary: {summary}")
        lines.append("")
    return "\n".join(lines).rstrip()
