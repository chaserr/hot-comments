"""导出器：CSV / JSON / Markdown。"""
from __future__ import annotations

import csv
import json
from collections.abc import Iterable
from pathlib import Path

from ..models import ClassifiedComment


_FIELDS = [
    "platform",
    "category",
    "sub_category",
    "sentiment",
    "likes",
    "author",
    "posted_at",
    "content",
    "source_url",
    "parent_post_title",
    "parent_post_url",
    "keywords",
]


def to_csv(items: Iterable[ClassifiedComment], path: str | Path) -> Path:
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=_FIELDS)
        writer.writeheader()
        for it in items:
            c = it.comment
            writer.writerow(
                {
                    "platform": c.platform.value,
                    "category": it.category,
                    "sub_category": it.sub_category or "",
                    "sentiment": it.sentiment.value,
                    "likes": c.likes,
                    "author": c.author,
                    "posted_at": c.posted_at.isoformat(),
                    "content": c.content,
                    "source_url": str(c.source_url),
                    "parent_post_title": c.parent_post_title or "",
                    "parent_post_url": str(c.parent_post_url) if c.parent_post_url else "",
                    "keywords": "/".join(it.keywords),
                }
            )
    return p


def to_json(items: Iterable[ClassifiedComment], path: str | Path) -> Path:
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = [it.model_dump(mode="json") for it in items]
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def to_markdown(items: list[ClassifiedComment], path: str | Path, keyword: str) -> Path:
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = [f"# 关键词「{keyword}」高赞评论汇总", ""]

    # 按 category 分组
    by_cat: dict[str, list[ClassifiedComment]] = {}
    for it in items:
        by_cat.setdefault(it.category, []).append(it)

    for cat in sorted(by_cat.keys(), key=lambda k: -len(by_cat[k])):
        lines.append(f"## {cat} ({len(by_cat[cat])})")
        lines.append("")
        for it in sorted(by_cat[cat], key=lambda x: -x.comment.likes)[:20]:
            c = it.comment
            sub = f" / {it.sub_category}" if it.sub_category else ""
            lines.append(
                f"- **[{c.platform.value}]** 👍 {c.likes:>5}  "
                f"`{it.sentiment.value}`{sub}"
            )
            lines.append(f"  > {_oneline(c.content)}")
            lines.append(f"  [{c.parent_post_title or '原帖'}]({c.source_url})")
            lines.append("")
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def _oneline(text: str, limit: int = 280) -> str:
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text
