"""平台适配器抽象基类。

每个平台只需要实现 `search_comments`，返回一个 `Comment` 的异步迭代器。

某些适配器（如 MediaCrawler）会聚合多个子平台。它们应当覆写 `supported_platforms`
返回所有可见的子平台，并在 `search_comments` 里尊重 `wanted_platforms` 过滤。
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone

from ..models import Comment, Platform

logger = logging.getLogger(__name__)


class PlatformAdapter(ABC):
    """所有平台爬取器的统一接口。"""

    platform: Platform

    @property
    def supported_platforms(self) -> list[Platform]:
        """该适配器能产出的所有平台。默认就是 `self.platform`。"""
        return [self.platform]

    @abstractmethod
    async def search_comments(
        self,
        keyword: str,
        *,
        since: datetime,
        min_likes: int,
        limit: int,
        wanted_platforms: set[Platform] | None = None,
    ) -> AsyncIterator[Comment]:
        """按关键词搜索，返回点赞数 >= `min_likes`、发布时间 >= `since` 的评论。

        如果 `wanted_platforms` 非空，适配器应当只产出 platform ∈ 集合 的评论。
        实现应当尽量按热度/点赞排序，以便上游可以提前 break。
        """
        ...
        if False:
            yield  # pragma: no cover - 让类型检查识别为 async generator


def cutoff(days: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


# 平台展示名（前端 UI 用）
PLATFORM_LABELS: dict[Platform, str] = {
    Platform.REDDIT: "Reddit",
    Platform.HACKERNEWS: "Hacker News",
    Platform.YOUTUBE: "YouTube",
    Platform.XHS: "小红书",
    Platform.DOUYIN: "抖音",
    Platform.WEIBO: "微博",
    Platform.ZHIHU: "知乎",
    Platform.BILIBILI: "B 站",
    Platform.UNKNOWN: "未知",
}
