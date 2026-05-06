"""YouTube 适配器（Data API v3）。

需要 https://console.cloud.google.com/apis/credentials 创建 API Key，
启用 YouTube Data API v3。每天有 10000 quota，搜索 + 评论拉取较费 quota，
请合理配额。
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import datetime, timezone

from dateutil import parser as dtparser

from ..models import Comment, Platform
from . import PlatformAdapter

logger = logging.getLogger(__name__)


class YouTubeAdapter(PlatformAdapter):
    platform = Platform.YOUTUBE

    def __init__(self, api_key: str) -> None:
        from googleapiclient.discovery import build

        self._yt = build("youtube", "v3", developerKey=api_key, cache_discovery=False)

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
        # 1. 按关键词搜热门视频（按观看数排序）
        # 2. 对每个视频取热门评论
        # 3. 按 likes 过滤
        published_after = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        def _search_videos() -> list[str]:
            try:
                resp = (
                    self._yt.search()
                    .list(
                        q=keyword,
                        part="id",
                        type="video",
                        order="viewCount",
                        maxResults=20,
                        publishedAfter=published_after,
                    )
                    .execute()
                )
                return [it["id"]["videoId"] for it in resp.get("items", []) if "videoId" in it["id"]]
            except Exception as exc:  # noqa: BLE001
                logger.warning("youtube search failed: %s", exc)
                return []

        def _fetch_comments(video_id: str, want: int) -> list[Comment]:
            out: list[Comment] = []
            page_token: str | None = None
            try:
                while len(out) < want:
                    req = self._yt.commentThreads().list(
                        part="snippet",
                        videoId=video_id,
                        order="relevance",  # YouTube 的 "热门" 排序
                        maxResults=min(100, want - len(out)),
                        pageToken=page_token,
                        textFormat="plainText",
                    )
                    resp = req.execute()
                    for item in resp.get("items", []):
                        snip = item["snippet"]["topLevelComment"]["snippet"]
                        likes = int(snip.get("likeCount", 0))
                        if likes < min_likes:
                            continue
                        published = dtparser.isoparse(snip["publishedAt"])
                        if published < since:
                            continue
                        out.append(
                            Comment(
                                id=item["id"],
                                platform=self.platform,
                                content=snip.get("textDisplay", ""),
                                likes=likes,
                                author=snip.get("authorDisplayName", ""),
                                posted_at=published,
                                source_url=(
                                    f"https://www.youtube.com/watch?v={video_id}"
                                    f"&lc={item['id']}"
                                ),
                                parent_post_url=f"https://www.youtube.com/watch?v={video_id}",
                                language="en",
                            )
                        )
                    page_token = resp.get("nextPageToken")
                    if not page_token:
                        break
            except Exception as exc:  # noqa: BLE001
                # 评论关闭、私有视频等都会抛异常，忽略即可
                logger.debug("youtube comments for %s failed: %s", video_id, exc)
            return out

        video_ids = await asyncio.to_thread(_search_videos)
        per_video = max(20, limit // max(1, len(video_ids)))
        all_comments: list[Comment] = []
        for vid in video_ids:
            if len(all_comments) >= limit:
                break
            cs = await asyncio.to_thread(_fetch_comments, vid, per_video)
            all_comments.extend(cs)
        for c in sorted(all_comments, key=lambda x: x.likes, reverse=True)[:limit]:
            yield c
