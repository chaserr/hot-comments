"""分类器子包入口。

提供三种实现：
- `RuleClassifier`: jieba + 词表，零依赖、离线、快。
- `LLMClassifier`: 用 Anthropic API 做精细分类（可选）。
- `HybridClassifier`: 先规则后 LLM 兜底，性价比最高。
"""
from __future__ import annotations

from .base import Classifier
from .rule import RuleClassifier
from .sentiment import SentimentScorer

__all__ = ["Classifier", "RuleClassifier", "SentimentScorer"]
