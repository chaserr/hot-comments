"""MediaCrawler 适配器：接入小红书 / 抖音 / 微博 / 知乎。

MediaCrawler (https://github.com/NanmiCoder/MediaCrawler) 是一个开源的多平台爬虫，
通过 Playwright 模拟浏览器抓取数据。它本身是一个独立项目，不能直接当作 pip 包使用，
所以我们采用 "subprocess + 读取输出文件" 的集成方式：

1. 用 subprocess 启动 MediaCrawler，指定平台、关键词、抓取类型；
2. MediaCrawler 把结果写入它仓库下的 `data/<platform>/json/*.json`；
3. 我们读取这些 JSON 并转换成统一的 `Comment` 模型。

首次使用每个平台都要扫码登录，建议先在 MediaCrawler 仓库里手动跑一次完成登录，
本工具只读取现有数据时设置 `enabled=true` 但 `skip_invoke=true` 即可。
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..models import Comment, Platform
from . import PlatformAdapter

logger = logging.getLogger(__name__)


# 各平台在 MediaCrawler 输出 JSON 中的字段名差异。
# 字段映射通过函数返回 (id, content, likes, author, ts, source_url, post_title, post_url)。
PlatformParser = Callable[[dict[str, Any]], dict[str, Any] | None]


def _parse_xhs(row: dict[str, Any]) -> dict[str, Any] | None:
    cid = row.get("comment_id")
    nid = row.get("note_id")
    if not cid or not nid:
        return None
    return {
        "id": str(cid),
        "content": row.get("content", "").strip(),
        "likes": _to_int(row.get("like_count")),
        "author": row.get("nickname", ""),
        "ts": _to_dt(row.get("create_time")),
        "source_url": f"https://www.xiaohongshu.com/explore/{nid}",
        "post_title": row.get("note_title"),
        "post_url": f"https://www.xiaohongshu.com/explore/{nid}",
    }


def _parse_douyin(row: dict[str, Any]) -> dict[str, Any] | None:
    cid = row.get("comment_id")
    aid = row.get("aweme_id")
    if not cid or not aid:
        return None
    return {
        "id": str(cid),
        "content": row.get("content", "").strip(),
        "likes": _to_int(row.get("like_count") or row.get("digg_count")),
        "author": row.get("nickname", ""),
        "ts": _to_dt(row.get("create_time")),
        "source_url": f"https://www.douyin.com/video/{aid}",
        "post_title": row.get("aweme_desc"),
        "post_url": f"https://www.douyin.com/video/{aid}",
    }


def _parse_weibo(row: dict[str, Any]) -> dict[str, Any] | None:
    cid = row.get("comment_id")
    nid = row.get("note_id") or row.get("mblog_id")
    if not cid or not nid:
        return None
    return {
        "id": str(cid),
        "content": row.get("content", "").strip(),
        "likes": _to_int(row.get("like_count") or row.get("attitudes_count")),
        "author": row.get("nickname", ""),
        "ts": _to_dt(row.get("create_time")),
        "source_url": f"https://weibo.com/detail/{nid}",
        "post_title": row.get("note_title"),
        "post_url": f"https://weibo.com/detail/{nid}",
    }


def _parse_zhihu(row: dict[str, Any]) -> dict[str, Any] | None:
    cid = row.get("comment_id")
    aid = row.get("content_id") or row.get("answer_id")
    if not cid or not aid:
        return None
    return {
        "id": str(cid),
        "content": row.get("content", "").strip(),
        "likes": _to_int(row.get("vote_count") or row.get("like_count")),
        "author": row.get("nickname", ""),
        "ts": _to_dt(row.get("create_time")),
        "source_url": f"https://www.zhihu.com/answer/{aid}",
        "post_title": row.get("question_title"),
        "post_url": f"https://www.zhihu.com/answer/{aid}",
    }


PARSERS: dict[str, tuple[Platform, PlatformParser]] = {
    "xhs": (Platform.XHS, _parse_xhs),
    "dy": (Platform.DOUYIN, _parse_douyin),
    "wb": (Platform.WEIBO, _parse_weibo),
    "zhihu": (Platform.ZHIHU, _parse_zhihu),
}

# CLI `--platform` 短码 → MediaCrawler 输出目录名（store/<x>/_store_impl.py 中
# `AsyncFileWriter(platform=...)` 用的字串）。来源：MediaCrawler 源码。
PLATFORM_OUTPUT_DIR: dict[str, str] = {
    "xhs": "xhs",
    "dy": "douyin",
    "ks": "kuaishou",
    "bili": "bili",
    "wb": "weibo",
    "tieba": "tieba",
    "zhihu": "zhihu",
}


class MediaCrawlerAdapter(PlatformAdapter):
    """统一接入 MediaCrawler 支持的中文平台。

    与其它适配器不同，这个适配器内部包含多个平台。`platform` 字段无意义，
    实际产出的 `Comment` 会按 source 各自标注真实 platform。
    """

    platform = Platform.UNKNOWN  # placeholder

    def __init__(
        self,
        repo_path: str,
        python: str = "python3",
        platforms: Iterable[str] = ("xhs", "dy", "wb", "zhihu"),
        login_type: str = "qrcode",
        headless: bool = False,
        save_data_option: str = "json",
        max_notes_per_keyword: int = 30,
        max_comments_per_note: int = 50,
        skip_invoke: bool = False,
    ) -> None:
        self._repo = Path(repo_path).expanduser().resolve()
        self._python = python
        self._platforms = list(platforms)
        self._login_type = login_type
        self._headless = headless
        self._save_data_option = save_data_option
        self._max_notes = max_notes_per_keyword
        self._max_comments = max_comments_per_note
        self._skip_invoke = skip_invoke

        if not self._repo.exists():
            raise FileNotFoundError(
                f"MediaCrawler 仓库不存在: {self._repo}\n"
                f"请先 `git clone https://github.com/NanmiCoder/MediaCrawler` "
                f"并在 config.yaml 中设置 mediacrawler.repo_path"
            )

    @property
    def supported_platforms(self) -> list[Platform]:
        return [PARSERS[p][0] for p in self._platforms if p in PARSERS]

    async def search_comments(
        self,
        keyword: str,
        *,
        since: datetime,
        min_likes: int,
        limit: int,
        wanted_platforms: set[Platform] | None = None,
    ) -> AsyncIterator[Comment]:
        # 把 wanted_platforms 解析回 MediaCrawler 的内部短代码
        active_codes: list[str] = []
        for code in self._platforms:
            if code not in PARSERS:
                logger.warning("未知 MediaCrawler 平台 %s, 跳过", code)
                continue
            plat_enum = PARSERS[code][0]
            if wanted_platforms is not None and plat_enum not in wanted_platforms:
                continue
            active_codes.append(code)
        if not active_codes:
            return
        per_platform_limit = max(1, limit // len(active_codes))
        for plat in active_codes:
            try:
                async for c in self._run_platform(plat, keyword, since, min_likes, per_platform_limit):
                    yield c
            except Exception as exc:  # noqa: BLE001
                logger.error("MediaCrawler 平台 %s 抓取失败: %s", plat, exc)

    async def _run_platform(
        self,
        plat: str,
        keyword: str,
        since: datetime,
        min_likes: int,
        limit: int,
    ) -> AsyncIterator[Comment]:
        if not self._skip_invoke:
            await self._invoke_mediacrawler(plat, keyword)
        platform, parser = PARSERS[plat]
        for row in self._read_outputs(plat, keyword):
            parsed = parser(row)
            if not parsed:
                continue
            if parsed["likes"] < min_likes:
                continue
            ts: datetime = parsed["ts"]
            if ts < since:
                continue
            if not parsed["content"]:
                continue
            try:
                yield Comment(
                    id=parsed["id"],
                    platform=platform,
                    content=parsed["content"],
                    likes=parsed["likes"],
                    author=parsed["author"],
                    posted_at=ts,
                    source_url=parsed["source_url"],
                    parent_post_title=parsed.get("post_title"),
                    parent_post_url=parsed.get("post_url"),
                    language="zh",
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("跳过格式异常行 %s: %s", parsed.get("id"), exc)
            limit -= 1
            if limit <= 0:
                return

    async def _invoke_mediacrawler(self, plat: str, keyword: str) -> None:
        """调用 MediaCrawler 进行一次抓取。"""
        cmd = [
            self._python,
            "main.py",
            "--platform",
            plat,
            "--lt",
            self._login_type,
            "--type",
            "search",
            "--keywords",
            keyword,
            "--save_data_option",
            self._save_data_option,
            "--get_comment",
            "yes",
        ]
        env_repo = str(self._repo)
        logger.info("启动 MediaCrawler: cwd=%s cmd=%s", env_repo, " ".join(cmd))
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=env_repo,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        # 这里不限时——首次扫码登录可能需要几十秒。生产环境可加 timeout。
        out, _ = await proc.communicate()
        if proc.returncode != 0:
            logger.warning(
                "MediaCrawler 返回码 %s, 末尾输出:\n%s",
                proc.returncode,
                (out or b"").decode("utf-8", errors="replace")[-2000:],
            )

    def _read_outputs(self, plat: str, keyword: str) -> Iterable[dict[str, Any]]:
        """读取 MediaCrawler 的输出文件。

        MediaCrawler 把数据写到 `data/<dir>/json/`，其中 `<dir>` 不一定等于 CLI
        平台短码（dy → douyin，wb → weibo，bili → bilibili，其他相同）。
        文件名形如 `search_comments_<日期>.json`。
        我们按修改时间倒序读最近若干个文件。
        """
        dir_name = PLATFORM_OUTPUT_DIR.get(plat, plat)
        out_dir = self._repo / "data" / dir_name / "json"
        if not out_dir.exists():
            logger.warning("MediaCrawler 输出目录不存在: %s", out_dir)
            return []
        files = sorted(
            (p for p in out_dir.glob("*comment*.json")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not files:
            logger.warning("%s 没有找到 comment JSON 输出", out_dir)
            return []
        rows: list[dict[str, Any]] = []
        for f in files[:5]:  # 只取最近 5 个文件，避免读到很久之前的旧数据
            try:
                payload = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(payload, list):
                    rows.extend(payload)
                elif isinstance(payload, dict) and "data" in payload:
                    rows.extend(payload["data"])
            except Exception as exc:  # noqa: BLE001
                logger.warning("读取 %s 失败: %s", f, exc)
        return rows


def _to_int(v: Any) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _to_dt(v: Any) -> datetime:
    if v is None:
        return datetime.now(timezone.utc)
    # MediaCrawler 输出的时间多为秒级 timestamp（int 或 str）
    try:
        ts = int(v)
        # 毫秒级时间戳兼容
        if ts > 10_000_000_000:
            ts //= 1000
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    except (TypeError, ValueError):
        pass
    # 也可能是 ISO string
    try:
        from dateutil import parser as dtparser

        return dtparser.parse(str(v)).astimezone(timezone.utc)
    except Exception:  # noqa: BLE001
        return datetime.now(timezone.utc)
