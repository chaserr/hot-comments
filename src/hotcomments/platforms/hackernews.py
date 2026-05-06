"""Hacker News 适配器。

HN 通过 Algolia 提供公开搜索 API，无需鉴权。
docs: https://hn.algolia.com/api

注意：HN 不公开每条评论的 upvote 数。我们采取近似策略——先搜出关键词下点赞高的
story，再拉其下的所有评论，把评论的 likes 字段记为「所在 story 的 points」。
这意味着同一个 thread 下所有评论 likes 相同，但能正确反映「这条评论来自一个高赞讨论」。
"""
from __future__ import annotations

import html
import logging
import re
from collections.abc import AsyncIterator
from datetime import datetime, timezone

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from ..models import Comment, Platform
from . import PlatformAdapter

logger = logging.getLogger(__name__)

SEARCH_URL = "https://hn.algolia.com/api/v1/search"
ITEM_URL = "https://hn.algolia.com/api/v1/items/{id}"
WEB_ITEM_URL = "https://news.ycombinator.com/item?id={id}"


class HackerNewsAdapter(PlatformAdapter):
    platform = Platform.HACKERNEWS

    def __init__(self, timeout: float = 20.0, max_stories: int = 15) -> None:
        self._client = httpx.AsyncClient(timeout=timeout)
        self._max_stories = max_stories

    async def aclose(self) -> None:
        await self._client.aclose()

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=8))
    async def _get(self, url: str, params: dict | None = None) -> dict:
        r = await self._client.get(url, params=params)
        r.raise_for_status()
        return r.json()

    async def search_comments(
        self,
        keyword: str,
        *,
        since: datetime,
        min_likes: int,
        limit: int,
        wanted_platforms: set[Platform] | None = None,
    ) -> AsyncIterator[Comment]:
        if wanted_platforms is not None and self.platform not in wanted_platforms:
            return
        since_ts = int(since.timestamp())
        # 1. 搜热门 story
        stories = await self._get(
            SEARCH_URL,
            params={
                "query": keyword,
                "tags": "story",
                "numericFilters": f"created_at_i>={since_ts},points>={min_likes}",
                "hitsPerPage": self._max_stories,
            },
        )
        story_hits = stories.get("hits", [])
        if not story_hits:
            return
        yielded = 0
        for sh in story_hits:
            if yielded >= limit:
                return
            story_id = sh["objectID"]
            story_points = int(sh.get("points") or 0)
            story_title = sh.get("title") or ""
            # 2. 拉这个 story 的全部评论
            try:
                tree = await self._get(ITEM_URL.format(id=story_id))
            except httpx.HTTPError as exc:
                logger.warning("HN item %s 获取失败: %s", story_id, exc)
                continue
            for cm in _walk_comments(tree):
                if yielded >= limit:
                    return
                if not cm.get("text"):
                    continue
                created = cm.get("created_at_i")
                if created and created < since_ts:
                    continue
                yield Comment(
                    id=str(cm["id"]),
                    platform=self.platform,
                    content=_clean_html(cm["text"]),
                    likes=story_points,  # 近似：用 story 的 points
                    author=cm.get("author") or "",
                    posted_at=datetime.fromtimestamp(
                        created or 0, tz=timezone.utc
                    ),
                    source_url=WEB_ITEM_URL.format(id=cm["id"]),
                    parent_post_title=story_title,
                    parent_post_url=sh.get("url") or WEB_ITEM_URL.format(id=story_id),
                    language="en",
                )
                yielded += 1


def _walk_comments(node: dict) -> list[dict]:
    """深度优先遍历评论树。"""
    out: list[dict] = []
    for child in node.get("children") or []:
        # HN Algolia 的 tree node: id, type, author, text, created_at_i, children
        if child.get("type") == "comment":
            out.append(child)
        out.extend(_walk_comments(child))
    return out


_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _clean_html(text: str) -> str:
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return _WS_RE.sub(" ", text).strip()
