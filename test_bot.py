"""Automated unit and integration tests for the AI News Telegram Bot."""

from __future__ import annotations

import asyncio
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

from config import Settings, parse_send_time, resolve_topic
from formatter import format_news_messages
from news_scraper import (
    Article,
    build_google_news_rss_url,
    clean_html_snippet,
    normalize_title,
    normalize_url,
    parse_rss_xml,
)
from storage import Storage
from summarizer import summarize_articles

SAMPLE_RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>AI News</title>
    <item>
      <title>OpenAI Launches Faster Model &amp; New API - TechCrunch</title>
      <link>https://news.google.com/rss/articles/abc123?oc=5&amp;utm_source=rss</link>
      <pubDate>Tue, 29 Dec 2026 08:30:00 GMT</pubDate>
      <description>&lt;a href="https://example.com"&gt;OpenAI Launches Faster Model &amp; New API&lt;/a&gt;&amp;nbsp;&amp;nbsp;&lt;font color="#6f6f6f"&gt;TechCrunch&lt;/font&gt;</description>
      <source url="https://techcrunch.com">TechCrunch</source>
    </item>
    <item>
      <title>OpenAI Launches Faster Model &amp; New API - The Verge</title>
      <link>https://news.google.com/rss/articles/xyz789?oc=5</link>
      <pubDate>Tue, 29 Dec 2026 08:15:00 GMT</pubDate>
      <description>Duplicate headline from another outlet.</description>
      <source url="https://theverge.com">The Verge</source>
    </item>
    <item>
      <title>Google DeepMind Advances Protein Folding &lt;v3&gt; - Wired</title>
      <link>https://news.google.com/rss/articles/def456?oc=5</link>
      <pubDate>Tue, 29 Dec 2026 09:00:00 GMT</pubDate>
      <description>&lt;p&gt;New benchmark improves accuracy by 18 percent across test sets.&lt;/p&gt;</description>
      <source url="https://wired.com">Wired</source>
    </item>
  </channel>
</rss>
"""


class TestConfig(unittest.TestCase):
    def test_resolve_predefined_and_custom_topics(self) -> None:
        key, label, query = resolve_topic("genai")
        self.assertEqual(key, "genai")
        self.assertEqual(label, "Generative AI")
        self.assertIn("ChatGPT", query)

        c_key, c_label, c_query = resolve_topic("Quantum AI")
        self.assertEqual(c_key, "quantum ai")
        self.assertEqual(c_label, "Quantum Ai")
        self.assertEqual(c_query, '"quantum ai"')

    def test_parse_send_time_valid_and_invalid(self) -> None:
        t, tz = parse_send_time("08:45", "Asia/Kolkata")
        self.assertEqual((t.hour, t.minute), (8, 45))
        self.assertEqual(tz.key, "Asia/Kolkata")

        with self.assertRaises(ValueError):
            parse_send_time("25:99", "UTC")
        with self.assertRaises(ValueError):
            parse_send_time("9am", "UTC")

    def test_missing_token_raises_only_when_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("TELEGRAM_BOT_TOKEN=your_telegram_bot_token_here\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                Settings.from_env(env_path=env_file, require_token=True)


class TestNewsScraper(unittest.TestCase):
    def test_normalize_url_strips_tracking(self) -> None:
        u1 = normalize_url("HTTPS://Example.COM/news/story/?utm_source=x&oc=5&id=42")
        u2 = normalize_url("https://example.com/news/story?id=42")
        self.assertEqual(u1, u2)

    def test_normalize_title_strips_source_and_punct(self) -> None:
        t1 = normalize_title("AI Breakthrough: New Chip! - Reuters", "Reuters")
        t2 = normalize_title("ai breakthrough new chip", "")
        self.assertEqual(t1, t2)

    def test_clean_html_snippet_drops_repeated_headline(self) -> None:
        raw = '<a href="https://x.com">Big AI Launch</a>&nbsp;&nbsp;<font>TechNews</font>'
        self.assertEqual(clean_html_snippet(raw, title="Big AI Launch", source="TechNews"), "")

        raw_real = "<p>Startups raised <b>$2B</b> for AI infrastructure this quarter.</p>"
        self.assertEqual(
            clean_html_snippet(raw_real, title="Funding Report", source="Bloomberg"),
            "Startups raised $2B for AI infrastructure this quarter.",
        )

    def test_build_rss_url_includes_when_and_locale(self) -> None:
        url = build_google_news_rss_url('"artificial intelligence"', lang="en-IN", country="IN", when="1d")
        self.assertIn("https://news.google.com/rss/search?q=", url)
        self.assertIn("when%3A1d", url)
        self.assertIn("hl=en-IN", url)
        self.assertIn("gl=IN", url)
        self.assertIn("ceid=IN%3Aen", url)

    def test_parse_rss_xml_sorts_newest_first_and_deduplicates(self) -> None:
        articles = parse_rss_xml(SAMPLE_RSS_XML, topic="ai", tz=ZoneInfo("Asia/Kolkata"))
        self.assertEqual(len(articles), 2)  # Third item is duplicate title of first!
        self.assertEqual(articles[0].source, "Wired")  # 09:00 GMT is newer than 08:30 GMT
        self.assertIn("Google DeepMind Advances Protein Folding <v3>", articles[0].title)
        self.assertIn("18 percent", articles[0].snippet)
        self.assertEqual(articles[1].source, "TechCrunch")
        self.assertEqual(articles[1].snippet, "")  # Repeated headline stripped


class TestStorageAndDedup(unittest.TestCase):
    def test_persistent_dedup_by_url_and_title_and_per_chat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            store = Storage(db_path)

            art1 = Article.create(
                title="AI Model Released",
                url="https://example.com/ai-1?utm_source=abc",
                source="Site A",
            )
            art1_same_url = Article.create(
                title="Different Headline Same Story",
                url="https://example.com/ai-1?oc=5",
                source="Site B",
            )
            art1_same_title = Article.create(
                title="AI Model Released - Site C",
                url="https://another.com/story-99",
                source="Site C",
            )
            art2 = Article.create(
                title="Robotics Startup Raises Seed",
                url="https://example.com/robot-1",
                source="Site D",
            )

            fresh, skipped = store.filter_new_articles(101, [art1, art2], limit=5)
            self.assertEqual(len(fresh), 2)
            self.assertEqual(skipped, 0)
            store.mark_articles_sent(101, fresh)

            # Re-open SQLite from scratch to verify persistence across restarts.
            store_reopened = Storage(db_path)
            fresh_again, skipped_again = store_reopened.filter_new_articles(
                101, [art1_same_url, art1_same_title, art2], limit=5
            )
            self.assertEqual(len(fresh_again), 0)
            self.assertEqual(skipped_again, 3)

            # Different chat should still receive the articles!
            fresh_other_chat, skipped_other = store_reopened.filter_new_articles(202, [art1, art2], limit=5)
            self.assertEqual(len(fresh_other_chat), 2)
            self.assertEqual(skipped_other, 0)

    def test_subscribers_and_stats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Storage(Path(tmp) / "subs.db")
            sub = store.upsert_subscriber(12345, topic="ml", subscribed=True)
            self.assertEqual(sub["topic"], "ml")
            self.assertEqual(sub["subscribed"], 1)

            store.set_topic(12345, "robotics")
            self.assertEqual(store.get_subscriber(12345)["topic"], "robotics")

            store.set_subscribed(12345, False)
            self.assertEqual(store.get_active_subscribers(), [])

            stats = store.get_stats(chat_id=12345)
            self.assertEqual(stats["active_subscribers"], 0)
            self.assertEqual(stats["sent_articles"], 0)


class TestFormatterAndSummarizer(unittest.TestCase):
    def test_html_escaping_and_chunking(self) -> None:
        articles = [
            Article.create(
                title=f"AI Story <#{i}> & Benchmark",
                url=f"https://example.com/s/{i}",
                source="Tech & Co",
                published_display="29 Dec 2026, 09:00 AM",
                snippet="Detailed summary text " * 20,
            )
            for i in range(1, 8)
        ]
        chunks = format_news_messages(
            articles,
            topic_label="Artificial Intelligence",
            date_label="29 Dec 2026",
            max_length=1200,
        )
        self.assertGreater(len(chunks), 1)
        joined = "\n".join(chunks)
        self.assertIn("&lt;#1&gt; &amp; Benchmark", joined)
        self.assertIn("Tech &amp; Co", joined)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 1200)

    def test_summarizer_fallback_without_key(self) -> None:
        art = Article.create(
            title="New Chip",
            url="https://example.com/chip",
            snippet="A much faster AI inference chip was announced today.",
        )
        summaries, used_ai = summarize_articles([art], gemini_api_key="")
        self.assertFalse(used_ai)
        self.assertEqual(summaries, ["A much faster AI inference chip was announced today."])

    def test_summarizer_gemini_success_and_error_fallback(self) -> None:
        art = Article.create(title="Model X", url="https://example.com/x", snippet="Snippet text.")
        good_resp = MagicMock()
        good_resp.raise_for_status.return_value = None
        good_resp.json.return_value = {
            "candidates": [
                {"content": {"parts": [{"text": '["Model X delivers faster reasoning on mobile devices."]'}]}}
            ]
        }
        good_session = MagicMock()
        good_session.post.return_value = good_resp
        summaries, used_ai = summarize_articles([art], gemini_api_key="fake-key", session=good_session)
        self.assertTrue(used_ai)
        self.assertEqual(summaries, ["Model X delivers faster reasoning on mobile devices."])

        bad_session = MagicMock()
        import requests
        bad_session.post.side_effect = requests.ConnectionError("Network down")
        summaries_fb, used_ai_fb = summarize_articles([art], gemini_api_key="fake-key", session=bad_session)
        self.assertFalse(used_ai_fb)
        self.assertEqual(summaries_fb, ["Snippet text."])


class TestDeliveryWorkflow(unittest.TestCase):
    def test_marks_sent_only_after_telegram_delivery_succeeds(self) -> None:
        from bot import deliver_digest_to_chat

        with tempfile.TemporaryDirectory() as tmp:
            store = Storage(Path(tmp) / "delivery.db")
            settings = SimpleNamespace(
                news_count=5,
                news_lang="en-IN",
                news_country="IN",
                tz=ZoneInfo("Asia/Kolkata"),
                gemini_api_key="",
                gemini_model="gemini-2.5-flash",
                daily_send_time_str="09:00",
                timezone_name="Asia/Kolkata",
                daily_send_time=dt.time(9, 0, tzinfo=ZoneInfo("Asia/Kolkata")),
            )
            articles = [
                Article.create(title=f"AI News {i}", url=f"https://example.com/{i}", source="NewsSite")
                for i in range(1, 6)
            ]

            # 1) Simulate Telegram send failure -> DB must NOT mark articles sent!
            failing_bot = MagicMock()
            failing_bot.send_message = AsyncMock(side_effect=RuntimeError("Telegram temporarily unavailable"))
            with self.assertRaises(RuntimeError):
                asyncio.run(
                    deliver_digest_to_chat(
                        failing_bot,
                        store,
                        settings,
                        chat_id=999,
                        topic_key="ai",
                        prefetched_articles=articles,
                    )
                )
            self.assertEqual(store.get_stats(chat_id=999)["sent_articles"], 0)

            # 2) Simulate success -> all 5 sent and persisted!
            ok_bot = MagicMock()
            ok_bot.send_message = AsyncMock(return_value=None)
            sent, skipped = asyncio.run(
                deliver_digest_to_chat(
                    ok_bot,
                    store,
                    settings,
                    chat_id=999,
                    topic_key="ai",
                    prefetched_articles=articles,
                )
            )
            self.assertEqual((sent, skipped), (5, 0))
            self.assertEqual(store.get_stats(chat_id=999)["sent_articles"], 5)

            # 3) Second run with same feed -> 0 sent, 5 duplicates skipped!
            sent2, skipped2 = asyncio.run(
                deliver_digest_to_chat(
                    ok_bot,
                    store,
                    settings,
                    chat_id=999,
                    topic_key="ai",
                    prefetched_articles=articles,
                )
            )
            self.assertEqual((sent2, skipped2), (0, 5))


if __name__ == "__main__":
    unittest.main()
