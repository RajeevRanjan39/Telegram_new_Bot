"""SQLite persistence for duplicate prevention, subscribers, and run logs."""

from __future__ import annotations

from contextlib import contextmanager
import datetime as dt
import sqlite3
from pathlib import Path
from typing import Iterable, Iterator

from news_scraper import Article


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


class Storage:
    """Thread-safe lightweight SQLite wrapper (commits and closes each connection)."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS subscribers (
                    chat_id INTEGER PRIMARY KEY,
                    topic TEXT NOT NULL DEFAULT 'ai',
                    subscribed INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sent_articles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    url_hash TEXT NOT NULL,
                    title_hash TEXT NOT NULL,
                    title TEXT NOT NULL,
                    url TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT '',
                    topic TEXT NOT NULL DEFAULT 'ai',
                    sent_at TEXT NOT NULL,
                    UNIQUE(chat_id, url_hash),
                    UNIQUE(chat_id, title_hash)
                );

                CREATE INDEX IF NOT EXISTS idx_sent_chat_url
                    ON sent_articles(chat_id, url_hash);
                CREATE INDEX IF NOT EXISTS idx_sent_chat_title
                    ON sent_articles(chat_id, title_hash);

                CREATE TABLE IF NOT EXISTS run_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_type TEXT NOT NULL,
                    chat_id INTEGER,
                    topic TEXT,
                    sent_count INTEGER NOT NULL,
                    skipped_duplicates INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    # --- Duplicate detection & sent article history ---

    def is_duplicate(self, chat_id: int, article: Article) -> bool:
        """Return True if this URL or normalized headline was already sent to chat_id."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM sent_articles
                WHERE chat_id = ? AND (url_hash = ? OR title_hash = ?)
                LIMIT 1
                """,
                (chat_id, article.url_hash, article.title_hash),
            ).fetchone()
            return row is not None

    def filter_new_articles(
        self,
        chat_id: int,
        articles: Iterable[Article],
        limit: int = 5,
    ) -> tuple[list[Article], int]:
        """Filter out already-sent articles for chat_id and return (fresh, skipped_count)."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT url_hash, title_hash FROM sent_articles WHERE chat_id = ?",
                (chat_id,),
            ).fetchall()
        seen_urls = {r["url_hash"] for r in rows}
        seen_titles = {r["title_hash"] for r in rows}

        fresh: list[Article] = []
        skipped = 0
        for article in articles:
            if article.url_hash in seen_urls or article.title_hash in seen_titles:
                skipped += 1
                continue
            seen_urls.add(article.url_hash)
            seen_titles.add(article.title_hash)
            fresh.append(article)
            if len(fresh) >= limit:
                break
        return fresh, skipped

    def mark_articles_sent(self, chat_id: int, articles: Iterable[Article]) -> int:
        """Persist delivered articles so they will never be sent again to chat_id."""
        now = _utc_now_iso()
        rows = [
            (
                chat_id,
                a.url_hash,
                a.title_hash,
                a.title,
                a.url,
                a.source,
                a.topic,
                now,
            )
            for a in articles
        ]
        if not rows:
            return 0
        with self._connect() as conn:
            cursor = conn.executemany(
                """
                INSERT OR IGNORE INTO sent_articles
                    (chat_id, url_hash, title_hash, title, url, source, topic, sent_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            return cursor.rowcount

    def reset_sent_for_chat(self, chat_id: int) -> int:
        """Clear sent article history for a specific chat (useful for testing/demos)."""
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM sent_articles WHERE chat_id = ?", (chat_id,))
            return cursor.rowcount

    # --- Subscriber management ---

    def upsert_subscriber(
        self,
        chat_id: int,
        topic: str | None = None,
        subscribed: bool | None = None,
        default_topic: str = "ai",
    ) -> dict:
        now = _utc_now_iso()
        existing = self.get_subscriber(chat_id)
        if existing is None:
            new_topic = topic if topic is not None else default_topic
            new_sub = 1 if subscribed is None else int(bool(subscribed))
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO subscribers (chat_id, topic, subscribed, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (chat_id, new_topic, new_sub, now, now),
                )
        else:
            new_topic = topic if topic is not None else existing["topic"]
            new_sub = existing["subscribed"] if subscribed is None else int(bool(subscribed))
            with self._connect() as conn:
                conn.execute(
                    """
                    UPDATE subscribers
                    SET topic = ?, subscribed = ?, updated_at = ?
                    WHERE chat_id = ?
                    """,
                    (new_topic, new_sub, now, chat_id),
                )
        return self.get_subscriber(chat_id) or {}

    def get_subscriber(self, chat_id: int) -> dict | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT chat_id, topic, subscribed, created_at, updated_at FROM subscribers WHERE chat_id = ?",
                (chat_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_active_subscribers(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT chat_id, topic, subscribed, created_at, updated_at FROM subscribers WHERE subscribed = 1"
            ).fetchall()
            return [dict(r) for r in rows]

    def set_topic(self, chat_id: int, topic: str, default_topic: str = "ai") -> dict:
        return self.upsert_subscriber(chat_id, topic=topic, default_topic=default_topic)

    def set_subscribed(self, chat_id: int, subscribed: bool, default_topic: str = "ai") -> dict:
        return self.upsert_subscriber(chat_id, subscribed=subscribed, default_topic=default_topic)

    # --- Logging & stats ---

    def log_run(
        self,
        run_type: str,
        chat_id: int | None,
        topic: str | None,
        sent_count: int,
        skipped_duplicates: int,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO run_logs (run_type, chat_id, topic, sent_count, skipped_duplicates, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (run_type, chat_id, topic, sent_count, skipped_duplicates, _utc_now_iso()),
            )

    def get_stats(self, chat_id: int | None = None) -> dict:
        with self._connect() as conn:
            active_subs = conn.execute(
                "SELECT COUNT(*) AS c FROM subscribers WHERE subscribed = 1"
            ).fetchone()["c"]
            if chat_id is not None:
                sent_count = conn.execute(
                    "SELECT COUNT(*) AS c FROM sent_articles WHERE chat_id = ?",
                    (chat_id,),
                ).fetchone()["c"]
                last_run = conn.execute(
                    "SELECT created_at FROM run_logs WHERE chat_id = ? ORDER BY id DESC LIMIT 1",
                    (chat_id,),
                ).fetchone()
            else:
                sent_count = conn.execute(
                    "SELECT COUNT(*) AS c FROM sent_articles"
                ).fetchone()["c"]
                last_run = conn.execute(
                    "SELECT created_at FROM run_logs ORDER BY id DESC LIMIT 1"
                ).fetchone()
        return {
            "active_subscribers": active_subs,
            "sent_articles": sent_count,
            "last_run_at": last_run["created_at"] if last_run else None,
        }
