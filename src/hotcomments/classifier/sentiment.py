"""情感打分器。

中文用 snownlp（朴素贝叶斯，离线、轻量），英文用简单的词表规则。
返回 [-1, 1] 区间的情感分。
"""
from __future__ import annotations

import logging
import re
from functools import lru_cache

from ..models import Sentiment

logger = logging.getLogger(__name__)

# 简单英文情感词表（小型，fallback 用；想要高质量可换 vader）
_EN_POS = {
    "good", "great", "love", "loved", "awesome", "amazing", "best", "excellent",
    "fantastic", "wonderful", "nice", "happy", "thanks", "beautiful", "perfect",
}
_EN_NEG = {
    "bad", "hate", "worst", "terrible", "awful", "horrible", "stupid", "dumb",
    "boring", "ugly", "annoying", "sad", "angry", "useless", "broken", "fail",
}

_NON_LATIN = re.compile(r"[一-鿿]")


class SentimentScorer:
    def score(self, text: str, language: str = "zh") -> tuple[Sentiment, float]:
        if not text.strip():
            return Sentiment.NEUTRAL, 0.0
        if language == "zh" or _NON_LATIN.search(text):
            return self._score_zh(text)
        return self._score_en(text)

    def _score_zh(self, text: str) -> tuple[Sentiment, float]:
        try:
            sn = _snownlp(text[:500])  # 长评论截断，snownlp 慢
            # snownlp 返回 [0,1]，0 负面 1 正面，转成 [-1,1]
            score = (sn - 0.5) * 2
        except Exception as exc:  # noqa: BLE001
            logger.debug("snownlp 失败 fallback: %s", exc)
            return Sentiment.NEUTRAL, 0.0
        if score > 0.2:
            return Sentiment.POSITIVE, score
        if score < -0.2:
            return Sentiment.NEGATIVE, score
        return Sentiment.NEUTRAL, score

    def _score_en(self, text: str) -> tuple[Sentiment, float]:
        words = re.findall(r"[a-zA-Z']+", text.lower())
        pos = sum(1 for w in words if w in _EN_POS)
        neg = sum(1 for w in words if w in _EN_NEG)
        total = pos + neg
        if total == 0:
            return Sentiment.NEUTRAL, 0.0
        score = (pos - neg) / total
        if score > 0.2:
            return Sentiment.POSITIVE, score
        if score < -0.2:
            return Sentiment.NEGATIVE, score
        return Sentiment.NEUTRAL, score


@lru_cache(maxsize=10000)
def _snownlp(text: str) -> float:
    from snownlp import SnowNLP

    return float(SnowNLP(text).sentiments)
