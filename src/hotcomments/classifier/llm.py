"""可选 LLM 分类器（Anthropic）。

当 RuleClassifier 把评论归为 "其他"，或者 sub_category 为 None 时，
可以用 LLM 做一次精修，给出更合理的分类。

为了控制成本，建议只对 RuleClassifier 失败的样本调用，并启用 prompt caching。
"""
from __future__ import annotations

import logging
from collections.abc import Iterable

from ..models import ClassifiedComment, Comment, Sentiment
from .base import Classifier

logger = logging.getLogger(__name__)


SYSTEM_PROMPT = """你是一个评论分类助手。给定若干来自社交平台的评论，请输出每条评论的：
1. category: 一级主题（必填，自由发挥，但要言简意赅，2-4 字为佳）
2. sub_category: 二级主题（可选，2-4 字）
3. sentiment: positive / negative / neutral 之一
4. keywords: 命中或代表评论主旨的 1-3 个关键词

返回 JSON 数组，每个元素与输入评论一一对应，键名严格使用上述四个英文键。
"""


class LLMClassifier(Classifier):
    def __init__(self, api_key: str, model: str = "claude-haiku-4-5-20251001") -> None:
        try:
            import anthropic
        except ImportError as exc:
            raise RuntimeError("需要安装 anthropic: pip install hot-comments[llm]") from exc
        self._client = anthropic.Anthropic(api_key=api_key)
        self._model = model

    def classify(self, comments: Iterable[Comment]) -> list[ClassifiedComment]:
        items = list(comments)
        if not items:
            return []
        # 简单批量：每 batch 50 条
        out: list[ClassifiedComment] = []
        for i in range(0, len(items), 50):
            batch = items[i : i + 50]
            out.extend(self._classify_batch(batch))
        return out

    def _classify_batch(self, batch: list[Comment]) -> list[ClassifiedComment]:
        import json

        user_payload = json.dumps(
            [{"id": c.id, "platform": c.platform.value, "text": c.content[:500]} for c in batch],
            ensure_ascii=False,
        )
        try:
            resp = self._client.messages.create(
                model=self._model,
                max_tokens=4096,
                system=[
                    {
                        "type": "text",
                        "text": SYSTEM_PROMPT,
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
                messages=[{"role": "user", "content": user_payload}],
            )
            text = "".join(b.text for b in resp.content if hasattr(b, "text"))
            parsed = _extract_json(text)
        except Exception as exc:  # noqa: BLE001
            logger.warning("LLM 分类失败 fallback 到 '其他': %s", exc)
            parsed = []

        # 用 id 索引一下，避免顺序错位
        by_id = {str(p.get("id")): p for p in parsed if isinstance(p, dict)}
        out: list[ClassifiedComment] = []
        for cm in batch:
            row = by_id.get(cm.id, {})
            try:
                sent = Sentiment(row.get("sentiment", "neutral"))
            except ValueError:
                sent = Sentiment.NEUTRAL
            out.append(
                ClassifiedComment(
                    comment=cm,
                    category=row.get("category") or "其他",
                    sub_category=row.get("sub_category"),
                    sentiment=sent,
                    sentiment_score=0.0,
                    keywords=row.get("keywords") or [],
                )
            )
        return out


def _extract_json(text: str) -> list:
    """LLM 输出一般是合法 JSON，但偶尔有前后说明。提取第一个 [ ... ] 块。"""
    import json
    import re as _re

    text = text.strip()
    if text.startswith("["):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    m = _re.search(r"\[.*\]", text, _re.S)
    if not m:
        return []
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
