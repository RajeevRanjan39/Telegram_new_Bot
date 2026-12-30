"""Optional AI summarization (Gemini REST API) with clean RSS snippet fallback."""

from __future__ import annotations

import json
import logging
import re

import requests

from news_scraper import Article

logger = logging.getLogger(__name__)


def _trim_text(text: str, max_chars: int = 180) -> str:
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= max_chars:
        return cleaned
    clipped = cleaned[: max_chars - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{clipped}…"


def _extract_json_array(raw_text: str) -> list[str] | None:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\[.*\]", text, flags=re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    if isinstance(data, list) and all(isinstance(item, str) for item in data):
        return data
    return None


def summarize_articles(
    articles: list[Article],
    gemini_api_key: str = "",
    gemini_model: str = "gemini-2.5-flash",
    timeout: int = 20,
    session: requests.Session | None = None,
) -> tuple[list[str], bool]:
    """Return (summaries_list, used_ai_model) aligned with `articles`.

    When GEMINI_API_KEY is configured, requests concise 1-sentence AI summaries
    in a single batch API call. Otherwise (or on any API error), cleanly falls
    back to the stripped RSS snippet (which may be empty for snippet-less feeds).
    """
    fallback = [_trim_text(a.snippet) for a in articles]
    if not articles or not gemini_api_key:
        return fallback, False

    items_payload = []
    for idx, art in enumerate(articles, start=1):
        snippet_part = f" | Snippet: {art.snippet}" if art.snippet else ""
        items_payload.append(f"{idx}. Headline: {art.title} | Source: {art.source}{snippet_part}")

    prompt = (
        "Summarize each news item below in ONE concise, factual sentence (max 22 words). "
        "Do not invent facts beyond the headline and snippet. "
        "Return ONLY a JSON array of strings with the exact same length and order as the list.\n\n"
        + "\n".join(items_payload)
    )

    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{gemini_model}:generateContent"
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": gemini_api_key,
    }
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2},
    }

    http = session or requests.Session()
    try:
        resp = http.post(endpoint, headers=headers, json=body, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        raw_text = (
            data.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
        )
        parsed = _extract_json_array(raw_text)
        if parsed and len(parsed) == len(articles):
            return [_trim_text(s, max_chars=220) for s in parsed], True
        logger.warning("Gemini returned unexpected summary format; falling back to RSS snippets.")
    except (requests.RequestException, ValueError, KeyError, IndexError) as exc:
        logger.warning("Gemini summarization failed (%s); falling back to RSS snippets.", exc)

    return fallback, False
