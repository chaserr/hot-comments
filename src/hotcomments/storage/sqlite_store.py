"""SQLite 存储层。

用于：
- 跨次运行的去重（dedup_key 唯一）；
- 历史查询（看上次某关键词抓到了什么）；
- 提供给 Web UI 数据源。
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from ..models import ClassifiedComment, Comment, Platform, Sentiment

SCHEMA = """
CREATE TABLE IF NOT EXISTS comments (
    dedup_key TEXT PRIMARY KEY,
    id TEXT NOT NULL,
    platform TEXT NOT NULL,
    content TEXT NOT NULL,
    likes INTEGER NOT NULL,
    author TEXT,
    posted_at TEXT NOT NULL,
    source_url TEXT NOT NULL,
    parent_post_title TEXT,
    parent_post_url TEXT,
    language TEXT,
    category TEXT,
    sub_category TEXT,
    sentiment TEXT,
    sentiment_score REAL,
    keywords_json TEXT,
    keyword_query TEXT,
    fetched_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_query_likes
    ON comments(keyword_query, likes DESC);

CREATE INDEX IF NOT EXISTS idx_platform_posted
    ON comments(platform, posted_at DESC);
"""


class SQLiteStore:
    def __init__(self, path: str | Path) -> None:
        p = Path(path).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(p))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def upsert_many(self, items: Iterable[ClassifiedComment], keyword_query: str) -> int:
        now_iso = datetime.utcnow().isoformat()
        rows = []
        for it in items:
            c = it.comment
            rows.append(
                (
                    c.dedup_key,
                    c.id,
                    c.platform.value,
                    c.content,
                    c.likes,
                    c.author,
                    c.posted_at.isoformat(),
                    str(c.source_url),
                    c.parent_post_title,
                    str(c.parent_post_url) if c.parent_post_url else None,
                    c.language,
                    it.category,
                    it.sub_category,
                    it.sentiment.value,
                    it.sentiment_score,
                    json.dumps(it.keywords, ensure_ascii=False),
                    keyword_query,
                    now_iso,
                )
            )
        cur = self._conn.executemany(
            """
            INSERT INTO comments (
                dedup_key, id, platform, content, likes, author, posted_at,
                source_url, parent_post_title, parent_post_url, language,
                category, sub_category, sentiment, sentiment_score, keywords_json,
                keyword_query, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(dedup_key) DO UPDATE SET
                likes=excluded.likes,
                category=excluded.category,
                sub_category=excluded.sub_category,
                sentiment=excluded.sentiment,
                sentiment_score=excluded.sentiment_score,
                keywords_json=excluded.keywords_json,
                fetched_at=excluded.fetched_at
            """,
            rows,
        )
        self._conn.commit()
        return cur.rowcount

    def query(
        self,
        *,
        keyword_query: str | None = None,
        platform: str | None = None,
        category: str | None = None,
        min_likes: int = 0,
        limit: int = 200,
    ) -> list[ClassifiedComment]:
        sql = "SELECT * FROM comments WHERE likes >= ?"
        params: list = [min_likes]
        if keyword_query:
            sql += " AND keyword_query = ?"
            params.append(keyword_query)
        if platform:
            sql += " AND platform = ?"
            params.append(platform)
        if category:
            sql += " AND category = ?"
            params.append(category)
        sql += " ORDER BY likes DESC LIMIT ?"
        params.append(limit)
        cur = self._conn.execute(sql, params)
        return [_row_to_classified(r) for r in cur.fetchall()]

    def list_keywords(self) -> list[tuple[str, int]]:
        cur = self._conn.execute(
            "SELECT keyword_query, COUNT(*) FROM comments GROUP BY keyword_query ORDER BY 2 DESC"
        )
        return [(r[0], r[1]) for r in cur.fetchall()]


def _row_to_classified(r: sqlite3.Row) -> ClassifiedComment:
    comment = Comment(
        id=r["id"],
        platform=Platform(r["platform"]),
        content=r["content"],
        likes=r["likes"],
        author=r["author"] or "",
        posted_at=datetime.fromisoformat(r["posted_at"]),
        source_url=r["source_url"],
        parent_post_title=r["parent_post_title"],
        parent_post_url=r["parent_post_url"],
        language=r["language"] or "zh",
    )
    return ClassifiedComment(
        comment=comment,
        category=r["category"] or "其他",
        sub_category=r["sub_category"],
        sentiment=Sentiment(r["sentiment"] or "neutral"),
        sentiment_score=float(r["sentiment_score"] or 0.0),
        keywords=json.loads(r["keywords_json"] or "[]"),
    )
