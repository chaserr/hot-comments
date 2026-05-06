"""数据模型。

整个系统的核心是一条 `Comment`，它代表某个平台上、某条帖子/视频下、由某个用户发出的、
带有点赞数的评论。`ClassifiedComment` 在 `Comment` 之上挂载分类与情感结果。

所有模型都是 frozen 的 Pydantic 模型，避免在管线中被无意改写。
"""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class Platform(StrEnum):
    REDDIT = "reddit"
    HACKERNEWS = "hackernews"
    YOUTUBE = "youtube"
    XHS = "xiaohongshu"
    DOUYIN = "douyin"
    WEIBO = "weibo"
    ZHIHU = "zhihu"
    BILIBILI = "bilibili"
    UNKNOWN = "unknown"


class Sentiment(StrEnum):
    POSITIVE = "positive"
    NEGATIVE = "negative"
    NEUTRAL = "neutral"


class Comment(BaseModel):
    """一条来自某平台的评论。"""

    model_config = ConfigDict(frozen=True)

    id: str = Field(description="平台内唯一 ID，用于去重")
    platform: Platform
    content: str = Field(min_length=1)
    likes: int = Field(ge=0)
    author: str = ""
    posted_at: datetime
    source_url: HttpUrl
    parent_post_title: Optional[str] = None
    parent_post_url: Optional[HttpUrl] = None
    language: str = "zh"

    @property
    def dedup_key(self) -> str:
        return f"{self.platform.value}:{self.id}"


class ClassifiedComment(BaseModel):
    """带主题与情感分类结果的评论。"""

    model_config = ConfigDict(frozen=True)

    comment: Comment
    category: str = Field(description="一级主题分类，如 '情感'")
    sub_category: Optional[str] = Field(default=None, description="二级分类，如 '失恋'")
    sentiment: Sentiment = Sentiment.NEUTRAL
    sentiment_score: float = Field(default=0.0, ge=-1.0, le=1.0)
    keywords: list[str] = Field(default_factory=list, description="命中的分类关键词")


class SearchRequest(BaseModel):
    """一次搜索任务。"""

    keyword: str = Field(min_length=1)
    days: int = Field(default=365, ge=1, le=3650)
    min_likes: int = Field(default=0, ge=0)
    platforms: Optional[list[Platform]] = None
    per_platform_limit: int = Field(default=200, ge=1, le=10000)


class SearchSummary(BaseModel):
    """一次搜索的汇总信息。"""

    keyword: str
    total: int
    by_platform: dict[str, int]
    by_category: dict[str, int]
    by_sentiment: dict[str, int]
    fetched_at: datetime
