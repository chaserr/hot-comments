"""分类器测试。"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from hotcomments.classifier.rule import RuleClassifier
from hotcomments.models import Comment, Platform


TAXONOMY = Path(__file__).resolve().parents[1] / "config" / "taxonomy.yaml"


def make_comment(text: str, platform: Platform = Platform.HACKERNEWS, lang: str = "zh") -> Comment:
    return Comment(
        id=f"test-{abs(hash(text))}",
        platform=platform,
        content=text,
        likes=10,
        author="anon",
        posted_at=datetime.now(timezone.utc),
        source_url="https://example.com/x",
        language=lang,
    )


def test_rule_classifier_emotion():
    clf = RuleClassifier(TAXONOMY)
    out = clf.classify(
        [
            make_comment("分手以后真的很难走出来，每天都在想前任"),
            make_comment("跳槽之后工资涨了 30%，感觉裸辞的决定没错"),
            make_comment("ChatGPT 真的改变了我写代码的方式"),
            make_comment("天气不错"),  # 应该归入默认
        ]
    )
    cats = [c.category for c in out]
    assert cats[0] == "情感"
    assert out[0].sub_category == "失恋"
    assert cats[1] == "职场"
    assert cats[2] == "科技"
    assert cats[3] == "其他"


def test_rule_classifier_english():
    clf = RuleClassifier(TAXONOMY)
    out = clf.classify(
        [make_comment("This is great, I love it!", platform=Platform.REDDIT, lang="en")]
    )
    assert out[0].sentiment.value == "positive"
