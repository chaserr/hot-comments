"""基于词表 + jieba 的主题分类器。

对每条评论：
1. 用 jieba 切词（中文）或简单空格切词（英文）；
2. 与 taxonomy.yaml 里的关键词集合做匹配；
3. 命中数最多的二级类目获胜，对应一级类目作为 category。
4. 调用 SentimentScorer 给出情感倾向。

简单、快、可解释、易于人工迭代词表。
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

from ..models import ClassifiedComment, Comment
from .base import Classifier
from .sentiment import SentimentScorer

logger = logging.getLogger(__name__)


class RuleClassifier(Classifier):
    def __init__(self, taxonomy_path: str | Path) -> None:
        path = Path(taxonomy_path).expanduser()
        if not path.exists():
            raise FileNotFoundError(f"taxonomy 文件不存在: {path}")
        raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        self._default = raw.pop("_default", "其他")
        # 拍平成 (category, sub_category, keyword_set)
        self._rules: list[tuple[str, str, set[str]]] = []
        for cat, subs in raw.items():
            if not isinstance(subs, dict):
                continue
            for sub, keywords in subs.items():
                kw = {str(k).strip().lower() for k in keywords or [] if str(k).strip()}
                if kw:
                    self._rules.append((cat, sub, kw))
        # 预热 jieba（首次切词较慢）
        try:
            import jieba  # noqa: F401
        except ImportError:
            logger.warning("未安装 jieba，将退化为空格切词")

        self._sentiment = SentimentScorer()

    def classify(self, comments: Iterable[Comment]) -> list[ClassifiedComment]:
        out: list[ClassifiedComment] = []
        for cm in comments:
            tokens = _tokenize(cm.content, cm.language)
            scored = self._match(tokens)
            sentiment, sentiment_score = self._sentiment.score(cm.content, cm.language)
            if scored:
                cat, sub, kws = scored
            else:
                cat, sub, kws = self._default, None, []
            out.append(
                ClassifiedComment(
                    comment=cm,
                    category=cat,
                    sub_category=sub,
                    sentiment=sentiment,
                    sentiment_score=sentiment_score,
                    keywords=kws,
                )
            )
        return out

    def _match(self, tokens: set[str]) -> tuple[str, str, list[str]] | None:
        # 选命中关键词最多的 (cat, sub)；同票时取第一个
        best: tuple[str, str, list[str]] | None = None
        best_n = 0
        for cat, sub, kw in self._rules:
            hits = tokens & kw
            n = len(hits)
            if n > best_n:
                best_n = n
                best = (cat, sub, sorted(hits))
        return best


_NON_LATIN = re.compile(r"[一-鿿]")


def _tokenize(text: str, language: str) -> set[str]:
    text = text.lower()
    if language == "zh" or _NON_LATIN.search(text):
        try:
            import jieba

            return {t for t in jieba.lcut(text) if t.strip()}
        except ImportError:
            pass
    # 英文/其他：按非字母数字分割
    return {t for t in re.findall(r"[\w']+", text) if t}


# 便利函数：给定一组 ClassifiedComment，按主题/情感统计分布
def summarize(items: list[ClassifiedComment]) -> dict[str, Counter]:
    by_category: Counter = Counter()
    by_sub: Counter = Counter()
    by_sentiment: Counter = Counter()
    by_platform: Counter = Counter()
    for it in items:
        by_category[it.category] += 1
        if it.sub_category:
            by_sub[f"{it.category} / {it.sub_category}"] += 1
        by_sentiment[it.sentiment.value] += 1
        by_platform[it.comment.platform.value] += 1
    return {
        "by_category": by_category,
        "by_sub_category": by_sub,
        "by_sentiment": by_sentiment,
        "by_platform": by_platform,
    }
