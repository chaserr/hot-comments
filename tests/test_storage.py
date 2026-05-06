"""SQLite 存储测试。"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from hotcomments.models import ClassifiedComment, Comment, Platform, Sentiment
from hotcomments.storage import SQLiteStore


def make_classified(idx: int, likes: int) -> ClassifiedComment:
    return ClassifiedComment(
        comment=Comment(
            id=f"id-{idx}",
            platform=Platform.HACKERNEWS,
            content=f"test content {idx}",
            likes=likes,
            author="anon",
            posted_at=datetime.now(timezone.utc),
            source_url="https://example.com/x",
            language="en",
        ),
        category="科技",
        sub_category="AI",
        sentiment=Sentiment.POSITIVE,
        sentiment_score=0.5,
        keywords=["AI"],
    )


def test_upsert_and_query(tmp_path: Path):
    db = tmp_path / "test.db"
    store = SQLiteStore(db)
    store.upsert_many([make_classified(i, likes=100 + i) for i in range(5)], "AI")
    # 重复 upsert 不会创建新记录
    store.upsert_many([make_classified(0, likes=999)], "AI")

    rows = store.query(keyword_query="AI", min_likes=0, limit=100)
    assert len(rows) == 5
    # likes 应该被 upsert 更新
    assert rows[0].comment.likes == 999

    rows = store.query(keyword_query="AI", min_likes=200, limit=100)
    assert len(rows) == 1  # 只有 id-0 likes=999

    keywords = store.list_keywords()
    assert keywords == [("AI", 5)]
    store.close()
