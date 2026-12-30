"""Google News RSS scraper, cleaner, and intra-feed deduplicator."""

from __future__ import annotations

import datetime as dt
import hashlib
import html
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, quote_plus, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

TRACKING_QUERY_PARAMS = {
    "oc",
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "ref",
    "source",
}

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/130.0.0.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.5",
}


def normalize_url(url: str) -> str:
    """Normalize a URL for reliable duplicate detection."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    scheme = (parts.scheme or "https").lower()
    netloc = parts.netloc.lower()
    path = parts.path.rstrip("/")
    query_items = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in TRACKING_QUERY_PARAMS and not k.lower().startswith("utm_")
    ]
    query_items.sort()
    query = urlencode(query_items)
    return urlunsplit((scheme, netloc, path, query, ""))


def normalize_title(title: str, source: str = "") -> str:
    """Normalize a headline for duplicate detection across outlets."""
    text = html.unescape(title or "").strip()
    if source and text.lower().endswith(f" - {source.lower()}"):
        text = text[: -(len(source) + 3)]
    text = text.lower()
    text = re.sub(r"[^a-z0-9\s]+", " ", text)
    text = " ".join(text.split())
    return text


def sha256_text(text: str) -> str:
    """Return a SHA-256 hex digest of UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def split_title_and_source(raw_title: str, xml_source: str = "") -> tuple[str, str]:
    """Separate Google News headline and trailing ' - Source' suffix."""
    title = " ".join(html.unescape(raw_title or "").split())
    source = " ".join(html.unescape(xml_source or "").split())
    if source and title.endswith(f" - {source}"):
        title = title[: -(len(source) + 3)].strip()
    elif not source and " - " in title:
        head, tail = title.rsplit(" - ", 1)
        if head.strip() and 1 <= len(tail.strip()) <= 60:
            title, source = head.strip(), tail.strip()
    return title, source


def clean_html_snippet(raw_html: str, title: str = "", source: str = "") -> str:
    """Extract a readable plain-text snippet from RSS <description> HTML."""
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    text = " ".join(soup.get_text(separator=" ").split())
    text = html.unescape(text).strip()
    if not text:
        return ""

    # Google News RSS descriptions often just repeat "<title> <source>".
    norm_text = normalize_title(text)
    norm_headline = normalize_title(title, source)
    if source:
        norm_with_source = normalize_title(f"{title} {source}")
    else:
        norm_with_source = norm_headline
    if norm_text in {"", norm_headline, norm_with_source}:
        return ""
    # Strip trailing source if repeated at the end of a snippet.
    if source and text.lower().endswith(source.lower()):
        trimmed = text[: -len(source)].rstrip(" -–—•|\u00a0")
        if normalize_title(trimmed) == norm_headline:
            return ""
        text = trimmed.strip()
    return text


def format_pub_date(raw_date: str, tz: ZoneInfo | None = None) -> tuple[str, str, float]:
    """Return (iso_string, display_string, sort_timestamp) from an RSS pubDate."""
    if not raw_date:
        return "", "", 0.0
    try:
        parsed = parsedate_to_datetime(raw_date.strip())
    except (TypeError, ValueError, IndexError):
        return "", raw_date.strip(), 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    target_tz = tz or dt.timezone.utc
    local_dt = parsed.astimezone(target_tz)
    return (
        parsed.astimezone(dt.timezone.utc).isoformat(),
        local_dt.strftime("%d %b %Y, %I:%M %p"),
        parsed.timestamp(),
    )


@dataclass(frozen=True)
class Article:
    title: str
    url: str
    source: str
    published_at: str
    published_display: str
    snippet: str
    topic: str
    url_hash: str
    title_hash: str
    sort_timestamp: float = 0.0

    @classmethod
    def create(
        cls,
        title: str,
        url: str,
        source: str = "",
        published_at: str = "",
        published_display: str = "",
        snippet: str = "",
        topic: str = "ai",
        sort_timestamp: float = 0.0,
    ) -> "Article":
        norm_url = normalize_url(url) or url.strip()
        norm_title = normalize_title(title, source) or title.strip().lower()
        return cls(
            title=title.strip(),
            url=url.strip(),
            source=source.strip(),
            published_at=published_at,
            published_display=published_display,
            snippet=snippet.strip(),
            topic=topic,
            url_hash=sha256_text(norm_url),
            title_hash=sha256_text(norm_title),
            sort_timestamp=sort_timestamp,
        )


def build_google_news_rss_url(
    query: str,
    lang: str = "en-IN",
    country: str = "IN",
    when: str = "1d",
) -> str:
    """Build a Google News RSS search URL for recent news."""
    full_query = query.strip()
    if when and "when:" not in full_query.lower():
        full_query = f"({full_query}) when:{when}"
    lang_code = lang.split("-")[0] if "-" in lang else lang
    ceid = f"{country.upper()}:{lang_code}"
    encoded_q = quote_plus(full_query)
    return (
        f"https://news.google.com/rss/search"
        f"?q={encoded_q}&hl={quote_plus(lang)}&gl={quote_plus(country.upper())}&ceid={quote_plus(ceid)}"
    )


def parse_rss_xml(
    xml_text: str,
    topic: str = "ai",
    tz: ZoneInfo | None = None,
    limit: int | None = None,
) -> list[Article]:
    """Parse Google News RSS XML into deduplicated, newest-first Article objects."""
    if not xml_text or not xml_text.strip():
        return []
    root = ET.fromstring(xml_text)
    channel = root.find("channel")
    items = channel.findall("item") if channel is not None else root.findall(".//item")

    articles: list[Article] = []
    for item in items:
        raw_title = (item.findtext("title") or "").strip()
        raw_link = (item.findtext("link") or "").strip()
        raw_desc = (item.findtext("description") or "").strip()
        raw_pub = (item.findtext("pubDate") or "").strip()
        source_el = item.find("source")
        raw_source = (source_el.text or "").strip() if source_el is not None else ""

        if not raw_title or not raw_link:
            continue

        title, source = split_title_and_source(raw_title, raw_source)
        if not title:
            continue

        snippet = clean_html_snippet(raw_desc, title=title, source=source)
        published_at, published_display, sort_ts = format_pub_date(raw_pub, tz=tz)

        articles.append(
            Article.create(
                title=title,
                url=raw_link,
                source=source,
                published_at=published_at,
                published_display=published_display,
                snippet=snippet,
                topic=topic,
                sort_timestamp=sort_ts,
            )
        )

    # Sort newest first (stable so undated entries keep feed order).
    articles.sort(key=lambda a: a.sort_timestamp, reverse=True)

    # Deduplicate within the single RSS response by URL hash and title hash.
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    unique: list[Article] = []
    for article in articles:
        if article.url_hash in seen_urls or article.title_hash in seen_titles:
            continue
        seen_urls.add(article.url_hash)
        seen_titles.add(article.title_hash)
        unique.append(article)
        if limit is not None and len(unique) >= limit:
            break

    return unique


def fetch_news(
    query: str,
    topic: str = "ai",
    lang: str = "en-IN",
    country: str = "IN",
    tz: ZoneInfo | None = None,
    timeout: int = 15,
    when: str = "1d",
    fallback_when: str = "7d",
    min_articles: int = 5,
    session: requests.Session | None = None,
) -> list[Article]:
    """Fetch recent news from Google News RSS (expands window if < min_articles)."""
    http = session or requests.Session()
    windows = [when]
    if fallback_when and fallback_when != when:
        windows.append(fallback_when)

    best: list[Article] = []
    last_error: Exception | None = None

    for window in windows:
        url = build_google_news_rss_url(query, lang=lang, country=country, when=window)
        try:
            logger.info("Fetching Google News RSS (topic=%s, window=%s)", topic, window)
            response = http.get(url, headers=DEFAULT_HEADERS, timeout=timeout)
            response.raise_for_status()
            parsed = parse_rss_xml(response.text, topic=topic, tz=tz)
            if len(parsed) > len(best):
                best = parsed
            if len(best) >= min_articles:
                return best
        except (requests.RequestException, ET.ParseError) as exc:
            logger.warning("Failed RSS fetch for topic=%s window=%s: %s", topic, window, exc)
            last_error = exc

    if not best and last_error is not None:
        raise RuntimeError(f"Could not fetch Google News RSS feed: {last_error}") from last_error
    return best
