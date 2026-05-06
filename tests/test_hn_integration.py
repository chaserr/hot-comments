"""HN 适配器集成测试（依赖网络）。"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from hotcomments.platforms.hackernews import HackerNewsAdapter


@pytest.mark.asyncio
async def test_hn_search_returns_results():
    adapter = HackerNewsAdapter()
    since = datetime.now(timezone.utc) - timedelta(days=365)
    out = []
    try:
        async for c in adapter.search_comments("python", since=since, min_likes=0, limit=5):
            out.append(c)
            if len(out) >= 5:
                break
    finally:
        await adapter.aclose()
    assert len(out) >= 1
    for c in out:
        assert c.platform.value == "hackernews"
        assert c.content
        assert c.likes >= 0
