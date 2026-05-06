"""Reddit 适配器（基于 PRAW）。

需要在 https://www.reddit.com/prefs/apps 创建一个 "script" 类型的 app，
拿到 client_id 与 client_secret。无需登录用户即可读 public 数据。
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import datetime, timezone

from ..models import Comment, Platform
from . import PlatformAdapter

logger = logging.getLogger(__name__)


class RedditAdapter(PlatformAdapter):
    platform = Platform.REDDIT

    def __init__(self, client_id: str, client_secret: str, user_agent: str) -> None:
        # PRAW 是同步库，我们用 asyncio.to_thread 包一下避免阻塞。
        import praw  # 延迟导入，避免没装时报错

        self._reddit = praw.Reddit(
            client_id=client_id,
            client_secret=client_secret,
            user_agent=user_agent,
            check_for_async=False,
        )
        self._reddit.read_only = True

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
        # 策略：用 keyword 搜出热度最高的若干 submissions；对每个 submission
        # 取其下点赞最高的若干 comments；过滤后产出。
        time_filter = _time_filter_from_since(since)

        def _collect() -> list[Comment]:
            results: list[Comment] = []
            try:
                submissions = list(
                    self._reddit.subreddit("all").search(
                        keyword, sort="top", time_filter=time_filter, limit=50
                    )
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("reddit search failed: %s", exc)
                return results
            for sub in submissions:
                if len(results) >= limit:
                    break
                try:
                    sub.comment_sort = "top"
                    sub.comments.replace_more(limit=0)
                    for cm in sub.comments.list():
                        if len(results) >= limit:
                            break
                        score = int(getattr(cm, "score", 0) or 0)
                        if score < min_likes:
                            continue
                        body = getattr(cm, "body", None)
                        if not body or body in ("[deleted]", "[removed]"):
                            continue
                        created = float(getattr(cm, "created_utc", 0))
                        posted = datetime.fromtimestamp(created, tz=timezone.utc)
                        if posted < since:
                            continue
                        results.append(
                            Comment(
                                id=str(cm.id),
                                platform=self.platform,
                                content=body,
                                likes=score,
                                author=str(getattr(cm, "author", "") or ""),
                                posted_at=posted,
                                source_url=f"https://reddit.com{cm.permalink}",
                                parent_post_title=sub.title,
                                parent_post_url=sub.url,
                                language="en",
                            )
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("reddit submission %s failed: %s", sub.id, exc)
            return results

        comments = await asyncio.to_thread(_collect)
        # 按 likes 降序产出，外层迭代可视为已排序
        for c in sorted(comments, key=lambda x: x.likes, reverse=True):
            yield c


def _time_filter_from_since(since: datetime) -> str:
    """PRAW 的 time_filter 只接受枚举值。"""
    days = (datetime.now(timezone.utc) - since).days
    if days <= 1:
        return "day"
    if days <= 7:
        return "week"
    if days <= 31:
        return "month"
    if days <= 366:
        return "year"
    return "all"
