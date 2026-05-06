"""分类器抽象基类。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable

from ..models import ClassifiedComment, Comment


class Classifier(ABC):
    @abstractmethod
    def classify(self, comments: Iterable[Comment]) -> list[ClassifiedComment]:
        ...
