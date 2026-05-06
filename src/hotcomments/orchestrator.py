"""协调器：把多个平台、分类器、存储串起来。"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

from .classifier.base import Classifier
from .config import AppConfig
from .models import ClassifiedComment, Comment, Platform, SearchRequest
from .platforms import PlatformAdapter

logger = logging.getLogger(__name__)


def build_platforms(cfg: AppConfig) -> list[PlatformAdapter]:
    """根据配置构造启用的平台适配器列表。"""
    adapters: list[PlatformAdapter] = []
    if cfg.hackernews.enabled:
        from .platforms.hackernews import HackerNewsAdapter

        adapters.append(HackerNewsAdapter())
    if cfg.reddit.enabled and cfg.reddit.client_id and cfg.reddit.client_secret:
        from .platforms.reddit import RedditAdapter

        adapters.append(
            RedditAdapter(
                cfg.reddit.client_id,
                cfg.reddit.client_secret,
                cfg.reddit.user_agent,
            )
        )
    elif cfg.reddit.enabled:
        logger.warning("reddit 启用但未配置 client_id/secret，跳过")
    if cfg.youtube.enabled and cfg.youtube.api_key:
        from .platforms.youtube import YouTubeAdapter

        adapters.append(YouTubeAdapter(cfg.youtube.api_key))
    elif cfg.youtube.enabled:
        logger.warning("youtube 启用但未配置 api_key，跳过")
    if cfg.mediacrawler.enabled and cfg.mediacrawler.repo_path:
        from .platforms.mediacrawler import MediaCrawlerAdapter

        try:
            adapters.append(
                MediaCrawlerAdapter(
                    repo_path=cfg.mediacrawler.repo_path,
                    python=cfg.mediacrawler.python,
                    platforms=cfg.mediacrawler.platforms,
                    login_type=cfg.mediacrawler.login_type,
                    headless=cfg.mediacrawler.headless,
                    save_data_option=cfg.mediacrawler.save_data_option,
                    max_notes_per_keyword=cfg.mediacrawler.max_notes_per_keyword,
                    max_comments_per_note=cfg.mediacrawler.max_comments_per_note,
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("MediaCrawler 适配器初始化失败: %s", exc)
    return adapters


def build_classifier(cfg: AppConfig) -> Classifier:
    mode = cfg.classifier.mode
    if mode == "rule":
        from .classifier.rule import RuleClassifier

        return RuleClassifier(cfg.classifier.taxonomy_path)
    if mode == "llm":
        from .classifier.llm import LLMClassifier

        return LLMClassifier(cfg.classifier.llm.api_key, cfg.classifier.llm.model)
    if mode == "hybrid":
        return HybridClassifier(cfg)
    raise ValueError(f"未知 classifier.mode: {mode}")


class HybridClassifier(Classifier):
    """先用 RuleClassifier，'其他' 类用 LLM 兜底。"""

    def __init__(self, cfg: AppConfig) -> None:
        from .classifier.rule import RuleClassifier
        from .classifier.llm import LLMClassifier

        self._rule = RuleClassifier(cfg.classifier.taxonomy_path)
        self._llm: LLMClassifier | None = None
        if cfg.classifier.llm.api_key:
            try:
                self._llm = LLMClassifier(cfg.classifier.llm.api_key, cfg.classifier.llm.model)
            except Exception as exc:  # noqa: BLE001
                logger.warning("LLM 初始化失败 fallback rule-only: %s", exc)

    def classify(self, comments: Iterable[Comment]) -> list[ClassifiedComment]:
        ruled = self._rule.classify(comments)
        if not self._llm:
            return ruled
        # 把 "其他" 的拿去给 LLM 重跑
        unknown_idx = [i for i, c in enumerate(ruled) if c.category == "其他"]
        if not unknown_idx:
            return ruled
        unknown_comments = [ruled[i].comment for i in unknown_idx]
        re_classified = self._llm.classify(unknown_comments)
        for idx, new in zip(unknown_idx, re_classified, strict=False):
            ruled[idx] = new
        return ruled


async def search_and_classify(
    req: SearchRequest,
    adapters: list[PlatformAdapter],
    classifier: Classifier,
    *,
    on_platform_done: "callable | None" = None,
) -> list[ClassifiedComment]:
    """主流程：并发抓取 → 合并 → 去重 → 分类。"""
    since = datetime.now(timezone.utc) - timedelta(days=req.days)
    wanted: set[Platform] | None = set(req.platforms) if req.platforms else None
    # 第一层过滤：跳过完全不可能产出 wanted 平台的 adapter（节省并发槽位）
    if wanted is None:
        selected = adapters
    else:
        selected = [
            a for a in adapters if any(p in wanted for p in a.supported_platforms)
        ]

    async def _drain(a: PlatformAdapter) -> list[Comment]:
        out: list[Comment] = []
        try:
            async for c in a.search_comments(
                req.keyword,
                since=since,
                min_likes=req.min_likes,
                limit=req.per_platform_limit,
                wanted_platforms=wanted,
            ):
                out.append(c)
        except Exception as exc:  # noqa: BLE001
            logger.error("%s 抓取失败: %s", type(a).__name__, exc)
        if on_platform_done:
            on_platform_done(type(a).__name__, len(out))
        return out

    results = await asyncio.gather(*[_drain(a) for a in selected])
    flat: list[Comment] = []
    seen: set[str] = set()
    for batch in results:
        for c in batch:
            if c.dedup_key in seen:
                continue
            seen.add(c.dedup_key)
            flat.append(c)

    classified = classifier.classify(flat)
    classified.sort(key=lambda x: x.comment.likes, reverse=True)
    return classified
