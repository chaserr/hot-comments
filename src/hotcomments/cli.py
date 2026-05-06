"""命令行入口。

使用 Click 定义子命令，Rich 做漂亮表格输出。

主要子命令：
- search: 跑一次完整搜索 → 抓取 → 分类 → 入库 → 导出 + 表格展示
- show:   读 SQLite 中已有的数据，按平台/分类筛选展示
- web:    启动 FastAPI Web UI
"""
from __future__ import annotations

import asyncio
import logging
from collections import Counter
from datetime import datetime
from pathlib import Path

import click
from rich.console import Console
from rich.logging import RichHandler
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table

from .config import AppConfig, load_config_or_default
from .models import Platform, SearchRequest
from .orchestrator import build_classifier, build_platforms, search_and_classify
from .storage import SQLiteStore, to_csv, to_json, to_markdown

console = Console()


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(message)s",
        datefmt="%H:%M:%S",
        handlers=[RichHandler(console=console, rich_tracebacks=True, show_path=False)],
    )
    # 第三方库太吵，压一压
    for noisy in ("httpx", "urllib3", "googleapiclient.discovery_cache", "praw"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


@click.group()
@click.option("--config", "-c", default="config.yaml", show_default=True, help="配置文件路径")
@click.option("-v", "--verbose", is_flag=True, help="打印调试日志")
@click.pass_context
def main(ctx: click.Context, config: str, verbose: bool) -> None:
    """hot-comments: 聚合国内外平台高赞评论并分类。"""
    _setup_logging(verbose)
    ctx.ensure_object(dict)
    ctx.obj["cfg"] = load_config_or_default(config)
    ctx.obj["config_path"] = config


@main.command()
@click.argument("keyword")
@click.option("--days", default=None, type=int, help="抓取最近 N 天，默认读配置")
@click.option("--min-likes", default=None, type=int, help="最低点赞过滤")
@click.option("--limit", default=None, type=int, help="每平台最多抓多少条")
@click.option(
    "--platform",
    "platforms",
    multiple=True,
    type=click.Choice([p.value for p in Platform if p != Platform.UNKNOWN]),
    help="只跑指定平台，可重复",
)
@click.option("--export", default="all", type=click.Choice(["all", "csv", "json", "md", "none"]),
              help="导出哪些格式")
@click.option("--top", default=20, type=int, help="终端表格展示前 N 条")
@click.pass_context
def search(
    ctx: click.Context,
    keyword: str,
    days: int | None,
    min_likes: int | None,
    limit: int | None,
    platforms: tuple[str, ...],
    export: str,
    top: int,
) -> None:
    """按关键词搜索并分类，把结果写入 SQLite 与导出文件。"""
    cfg: AppConfig = ctx.obj["cfg"]

    req = SearchRequest(
        keyword=keyword,
        days=days or cfg.search.default_days,
        min_likes=min_likes if min_likes is not None else cfg.search.min_likes,
        per_platform_limit=limit or cfg.search.per_platform_limit,
        platforms=[Platform(p) for p in platforms] if platforms else None,
    )

    adapters = build_platforms(cfg)
    if not adapters:
        console.print(
            Panel(
                "[red]没有任何平台启用[/red]\n"
                "请编辑 config.yaml，把 `enabled: true` 至少打开一个，"
                "并填好 API key。最简单的可以从 hackernews 开始。",
                title="无可用平台",
            )
        )
        raise click.Abort

    enabled_names = ", ".join(type(a).__name__ for a in adapters)
    console.print(
        Panel(
            f"[bold]关键词[/bold] [cyan]{keyword}[/cyan]\n"
            f"[bold]平台[/bold] {enabled_names}\n"
            f"[bold]时间[/bold] 最近 {req.days} 天\n"
            f"[bold]最低点赞[/bold] {req.min_likes}\n"
            f"[bold]每平台上限[/bold] {req.per_platform_limit}",
            title="搜索任务",
        )
    )

    classifier = build_classifier(cfg)

    progress = Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"))
    counter: Counter = Counter()

    def on_done(name: str, n: int) -> None:
        counter[name] = n

    with progress:
        task_id = progress.add_task(f"抓取中… ({enabled_names})", total=None)
        results = asyncio.run(
            search_and_classify(req, adapters, classifier, on_platform_done=on_done)
        )
        progress.remove_task(task_id)

    if not results:
        console.print("[yellow]没抓到任何符合条件的评论。试试降低 --min-likes 或扩大 --days[/yellow]")
        return

    _print_summary_tables(results, top)

    # 入库
    store = SQLiteStore(cfg.storage.sqlite_path)
    try:
        store.upsert_many(results, keyword)
    finally:
        store.close()

    # 导出
    if export != "none":
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = Path(cfg.storage.export_dir) / f"{keyword}_{ts}"
        wrote: list[Path] = []
        if export in ("all", "csv"):
            wrote.append(to_csv(results, base.with_suffix(".csv")))
        if export in ("all", "json"):
            wrote.append(to_json(results, base.with_suffix(".json")))
        if export in ("all", "md"):
            wrote.append(to_markdown(results, base.with_suffix(".md"), keyword))
        for p in wrote:
            console.print(f"[green]✔ 已导出[/green] {p}")


@main.command()
@click.argument("keyword", required=False)
@click.option("--platform", "-p", default=None, type=str, help="按平台过滤")
@click.option("--category", default=None, type=str, help="按一级分类过滤")
@click.option("--min-likes", default=0, type=int)
@click.option("--limit", default=50, type=int)
@click.option("--top", default=50, type=int)
@click.pass_context
def show(
    ctx: click.Context,
    keyword: str | None,
    platform: str | None,
    category: str | None,
    min_likes: int,
    limit: int,
    top: int,
) -> None:
    """从已抓取的本地数据库读取并展示。"""
    cfg: AppConfig = ctx.obj["cfg"]
    store = SQLiteStore(cfg.storage.sqlite_path)
    try:
        if keyword is None:
            existing = store.list_keywords()
            if not existing:
                console.print("[yellow]数据库还是空的，先跑一次 hotcomments search <关键词>[/yellow]")
                return
            t = Table(title="已抓取过的关键词")
            t.add_column("关键词")
            t.add_column("条数", justify="right")
            for k, n in existing:
                t.add_row(k, str(n))
            console.print(t)
            return
        rows = store.query(
            keyword_query=keyword,
            platform=platform,
            category=category,
            min_likes=min_likes,
            limit=limit,
        )
    finally:
        store.close()
    if not rows:
        console.print("[yellow]没有匹配的记录[/yellow]")
        return
    _print_summary_tables(rows, top)


@main.command()
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8765, show_default=True, type=int)
@click.pass_context
def web(ctx: click.Context, host: str, port: int) -> None:
    """启动本地 Web UI。"""
    import uvicorn

    from .web.app import create_app

    cfg: AppConfig = ctx.obj["cfg"]
    app = create_app(cfg)
    console.print(f"[green]→ http://{host}:{port}[/green]")
    uvicorn.run(app, host=host, port=port, log_level="info")


def _print_summary_tables(results: list, top: int) -> None:
    """终端表格：分类分布 + 平台分布 + Top N 评论。"""
    by_cat: Counter = Counter()
    by_plat: Counter = Counter()
    by_sent: Counter = Counter()
    for it in results:
        by_cat[(it.category, it.sub_category or "-")] += 1
        by_plat[it.comment.platform.value] += 1
        by_sent[it.sentiment.value] += 1

    cat_table = Table(title="分类分布", show_header=True, header_style="bold magenta")
    cat_table.add_column("category")
    cat_table.add_column("sub", style="dim")
    cat_table.add_column("count", justify="right")
    for (cat, sub), n in by_cat.most_common(20):
        cat_table.add_row(cat, sub, str(n))

    plat_table = Table(title="平台分布", show_header=True, header_style="bold cyan")
    plat_table.add_column("platform")
    plat_table.add_column("count", justify="right")
    for k, n in by_plat.most_common():
        plat_table.add_row(k, str(n))

    sent_table = Table(title="情感分布", show_header=True, header_style="bold green")
    sent_table.add_column("sentiment")
    sent_table.add_column("count", justify="right")
    for k, n in by_sent.most_common():
        sent_table.add_row(k, str(n))

    console.print(cat_table)
    console.print(plat_table)
    console.print(sent_table)

    top_table = Table(
        title=f"Top {min(top, len(results))} 高赞评论",
        show_header=True,
        header_style="bold yellow",
    )
    top_table.add_column("👍", justify="right", style="bold yellow")
    top_table.add_column("平台")
    top_table.add_column("分类")
    top_table.add_column("情感")
    top_table.add_column("内容")
    for it in results[:top]:
        c = it.comment
        snippet = c.content if len(c.content) <= 100 else c.content[:97] + "…"
        snippet = snippet.replace("\n", " ")
        sub = f"\n[dim]/{it.sub_category}[/dim]" if it.sub_category else ""
        top_table.add_row(
            f"{c.likes}",
            c.platform.value,
            f"{it.category}{sub}",
            it.sentiment.value,
            snippet,
        )
    console.print(top_table)


if __name__ == "__main__":
    main()
