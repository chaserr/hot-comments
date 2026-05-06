"""FastAPI 应用。

接口：
- GET /                    -> 首页（Tailwind 单页 HTML）
- GET /api/platforms       -> 列出可选平台（前端 checkbox 渲染用）
- GET /api/keywords        -> 已抓取的关键词列表
- GET /api/comments?...    -> 按 keyword/platform/category 查询
- POST /api/search         -> 触发新一次抓取
"""
from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime
from typing import Any

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from ..config import AppConfig
from ..models import Platform, SearchRequest
from ..orchestrator import build_classifier, build_platforms, search_and_classify
from ..platforms import PLATFORM_LABELS
from ..storage import SQLiteStore

logger = logging.getLogger(__name__)


class SearchBody(BaseModel):
    """`/api/search` 的 JSON body。"""

    keyword: str = Field(min_length=1)
    days: int | None = None
    min_likes: int | None = None
    per_platform_limit: int | None = None
    platforms: list[str] | None = None


def create_app(cfg: AppConfig) -> FastAPI:
    app = FastAPI(title="hot-comments", version="0.1.0")

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return INDEX_HTML

    @app.get("/api/platforms")
    def platforms() -> list[dict[str, Any]]:
        adapters = build_platforms(cfg)
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for a in adapters:
            for p in a.supported_platforms:
                if p == Platform.UNKNOWN or p.value in seen:
                    continue
                seen.add(p.value)
                out.append(
                    {
                        "id": p.value,
                        "label": PLATFORM_LABELS.get(p, p.value),
                        "adapter": type(a).__name__,
                    }
                )
        return out

    @app.get("/api/keywords")
    def keywords() -> list[dict[str, Any]]:
        store = SQLiteStore(cfg.storage.sqlite_path)
        try:
            return [{"keyword": k, "count": n} for k, n in store.list_keywords()]
        finally:
            store.close()

    @app.get("/api/comments")
    def list_comments(
        keyword: str | None = None,
        platform: str | None = None,
        category: str | None = None,
        min_likes: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        store = SQLiteStore(cfg.storage.sqlite_path)
        try:
            rows = store.query(
                keyword_query=keyword,
                platform=platform,
                category=category,
                min_likes=min_likes,
                limit=limit,
            )
        finally:
            store.close()
        by_cat: Counter = Counter()
        by_plat: Counter = Counter()
        by_sent: Counter = Counter()
        items = []
        for it in rows:
            c = it.comment
            by_cat[it.category] += 1
            by_plat[c.platform.value] += 1
            by_sent[it.sentiment.value] += 1
            items.append(
                {
                    "id": c.id,
                    "platform": c.platform.value,
                    "content": c.content,
                    "likes": c.likes,
                    "author": c.author,
                    "posted_at": c.posted_at.isoformat(),
                    "source_url": str(c.source_url),
                    "parent_post_title": c.parent_post_title,
                    "category": it.category,
                    "sub_category": it.sub_category,
                    "sentiment": it.sentiment.value,
                    "keywords": it.keywords,
                }
            )
        return {
            "items": items,
            "total": len(items),
            "by_category": dict(by_cat.most_common()),
            "by_platform": dict(by_plat.most_common()),
            "by_sentiment": dict(by_sent.most_common()),
        }

    @app.post("/api/search")
    async def search(body: SearchBody = Body(...)) -> dict[str, Any]:
        adapters = build_platforms(cfg)
        if not adapters:
            raise HTTPException(400, "没有任何平台启用，请先在 config.yaml 中配置")
        try:
            req = SearchRequest(
                keyword=body.keyword,
                days=body.days or cfg.search.default_days,
                min_likes=body.min_likes if body.min_likes is not None else cfg.search.min_likes,
                per_platform_limit=body.per_platform_limit or cfg.search.per_platform_limit,
                platforms=[Platform(p) for p in body.platforms] if body.platforms else None,
            )
        except ValueError as exc:
            raise HTTPException(400, f"参数无效: {exc}") from exc
        classifier = build_classifier(cfg)
        try:
            results = await search_and_classify(req, adapters, classifier)
        except Exception as exc:  # noqa: BLE001
            logger.exception("search_and_classify failed")
            raise HTTPException(500, f"抓取失败: {exc}") from exc
        store = SQLiteStore(cfg.storage.sqlite_path)
        try:
            store.upsert_many(results, body.keyword)
        finally:
            store.close()
        return {
            "keyword": body.keyword,
            "fetched": len(results),
            "fetched_at": datetime.utcnow().isoformat(),
        }

    return app


INDEX_HTML = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<title>hot-comments</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<script src="https://cdn.tailwindcss.com"></script>
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif; }
  .platform-pill { display:inline-block; padding:1px 6px; border-radius:4px; font-size:11px; font-weight:500; }
</style>
</head>
<body class="bg-slate-50 text-slate-800">
<div class="max-w-6xl mx-auto p-6">
  <header class="flex items-center justify-between mb-6">
    <h1 class="text-2xl font-bold">🔥 hot-comments</h1>
    <a class="text-sm text-slate-500" href="https://github.com/" target="_blank">README →</a>
  </header>

  <section class="bg-white rounded-lg shadow p-4 mb-6">
    <div class="flex flex-wrap gap-2 items-center mb-3">
      <input id="keyword" class="border rounded px-3 py-2 flex-grow min-w-[200px]" placeholder="关键词，如 情感">
      <input id="days" type="number" class="border rounded px-3 py-2 w-24" placeholder="天数" value="365">
      <input id="minLikes" type="number" class="border rounded px-3 py-2 w-28" placeholder="最低点赞" value="100">
      <button id="searchBtn" class="bg-indigo-600 text-white px-4 py-2 rounded hover:bg-indigo-700">抓取</button>
      <button id="loadBtn" class="bg-slate-200 px-4 py-2 rounded hover:bg-slate-300">读已有</button>
    </div>
    <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
      <span class="text-slate-500">平台：</span>
      <label class="flex items-center gap-1 cursor-pointer">
        <input type="checkbox" id="platAll" checked> <span class="font-medium">全部</span>
      </label>
      <span id="platforms" class="flex flex-wrap gap-x-4 gap-y-1"></span>
      <span id="platformsEmpty" class="text-rose-500 hidden">未启用任何平台，请检查 config.yaml</span>
    </div>
    <div id="status" class="text-sm text-slate-500 mt-2"></div>
  </section>

  <section class="grid grid-cols-1 md:grid-cols-3 gap-4 mb-6">
    <div class="bg-white rounded-lg shadow p-4">
      <h2 class="font-semibold mb-2">📂 分类分布</h2>
      <div id="byCategory" class="text-sm space-y-1"></div>
    </div>
    <div class="bg-white rounded-lg shadow p-4">
      <h2 class="font-semibold mb-2">🌐 平台分布</h2>
      <div id="byPlatform" class="text-sm space-y-1"></div>
    </div>
    <div class="bg-white rounded-lg shadow p-4">
      <h2 class="font-semibold mb-2">😊 情感分布</h2>
      <div id="bySentiment" class="text-sm space-y-1"></div>
    </div>
  </section>

  <section class="bg-white rounded-lg shadow p-4">
    <div class="flex items-center justify-between mb-3">
      <h2 class="font-semibold">高赞评论</h2>
      <span id="total" class="text-sm text-slate-500"></span>
    </div>
    <div id="list" class="space-y-3"></div>
  </section>
</div>

<script>
const platformColors = {
  reddit: 'bg-orange-100 text-orange-800',
  hackernews: 'bg-amber-100 text-amber-800',
  youtube: 'bg-red-100 text-red-800',
  xiaohongshu: 'bg-pink-100 text-pink-800',
  douyin: 'bg-fuchsia-100 text-fuchsia-800',
  weibo: 'bg-rose-100 text-rose-800',
  zhihu: 'bg-blue-100 text-blue-800',
  bilibili: 'bg-sky-100 text-sky-800',
};
const sentimentColors = {
  positive: 'text-emerald-600',
  negative: 'text-rose-600',
  neutral: 'text-slate-500',
};

function setStatus(msg, isError) {
  const el = document.getElementById('status');
  el.textContent = msg;
  el.className = 'text-sm mt-2 ' + (isError ? 'text-rose-600' : 'text-slate-500');
}

function formatError(payload) {
  // FastAPI 验证错误：detail 是 [{loc, msg, type}, ...]；
  // HTTPException：detail 是字符串；其它情况兜底 JSON.stringify。
  if (!payload) return '未知错误';
  const d = payload.detail !== undefined ? payload.detail : payload;
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) {
    return d.map(e => {
      const loc = Array.isArray(e.loc) ? e.loc.join('.') : '';
      return loc ? `${loc}: ${e.msg || e.type || ''}` : (e.msg || JSON.stringify(e));
    }).join('; ');
  }
  if (typeof d === 'object') return d.msg || JSON.stringify(d);
  return String(d);
}

function renderDistribution(elemId, obj) {
  const el = document.getElementById(elemId);
  el.innerHTML = '';
  const total = Object.values(obj).reduce((a, b) => a + b, 0) || 1;
  Object.entries(obj).forEach(([k, v]) => {
    const pct = ((v * 100) / total).toFixed(1);
    el.insertAdjacentHTML('beforeend', `
      <div>
        <div class="flex justify-between"><span>${escapeHtml(k)}</span><span class="text-slate-500">${v} (${pct}%)</span></div>
        <div class="h-1.5 bg-slate-100 rounded"><div class="h-1.5 bg-indigo-400 rounded" style="width:${pct}%"></div></div>
      </div>`);
  });
}

function renderList(items) {
  document.getElementById('total').textContent = `${items.length} 条`;
  const list = document.getElementById('list');
  list.innerHTML = '';
  items.forEach(it => {
    const color = platformColors[it.platform] || 'bg-slate-100 text-slate-800';
    const sentColor = sentimentColors[it.sentiment] || 'text-slate-500';
    const sub = it.sub_category ? `<span class="text-slate-400"> / ${escapeHtml(it.sub_category)}</span>` : '';
    list.insertAdjacentHTML('beforeend', `
      <div class="border rounded p-3 hover:bg-slate-50">
        <div class="flex flex-wrap items-center gap-2 mb-1 text-xs">
          <span class="platform-pill ${color}">${it.platform}</span>
          <span class="font-mono text-yellow-700">👍 ${it.likes}</span>
          <span class="text-slate-700">${escapeHtml(it.category)}${sub}</span>
          <span class="${sentColor}">${it.sentiment}</span>
          <span class="text-slate-400 ml-auto">${escapeHtml(it.author || '匿名')}</span>
        </div>
        <p class="text-sm leading-relaxed whitespace-pre-wrap">${escapeHtml(it.content)}</p>
        <div class="text-xs text-slate-400 mt-1">
          ${it.parent_post_title ? `<span>📌 ${escapeHtml(it.parent_post_title)} · </span>` : ''}
          <a href="${it.source_url}" target="_blank" class="text-indigo-500 hover:underline">原文 ↗</a>
        </div>
      </div>`);
  });
}

function escapeHtml(s) {
  return (s || '').toString().replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
}

async function loadPlatforms() {
  try {
    const res = await fetch('/api/platforms');
    const list = await res.json();
    const wrap = document.getElementById('platforms');
    const empty = document.getElementById('platformsEmpty');
    wrap.innerHTML = '';
    if (!list.length) {
      empty.classList.remove('hidden');
      document.getElementById('platAll').disabled = true;
      return;
    }
    empty.classList.add('hidden');
    list.forEach(p => {
      const color = platformColors[p.id] || 'bg-slate-100 text-slate-800';
      wrap.insertAdjacentHTML('beforeend', `
        <label class="flex items-center gap-1 cursor-pointer">
          <input type="checkbox" class="plat-cb" value="${p.id}" checked>
          <span class="platform-pill ${color}">${escapeHtml(p.label)}</span>
        </label>`);
    });
    syncPlatAll();
    document.querySelectorAll('.plat-cb').forEach(cb => cb.addEventListener('change', syncPlatAll));
  } catch (e) {
    setStatus('加载平台列表失败: ' + e.message, true);
  }
}

function selectedPlatforms() {
  return Array.from(document.querySelectorAll('.plat-cb:checked')).map(cb => cb.value);
}

function syncPlatAll() {
  const all = document.querySelectorAll('.plat-cb');
  const checked = document.querySelectorAll('.plat-cb:checked');
  document.getElementById('platAll').checked = all.length > 0 && all.length === checked.length;
}

document.getElementById('platAll').addEventListener('change', e => {
  document.querySelectorAll('.plat-cb').forEach(cb => { cb.checked = e.target.checked; });
});

async function loadExisting() {
  const kw = document.getElementById('keyword').value.trim();
  const url = `/api/comments?limit=200${kw ? '&keyword=' + encodeURIComponent(kw) : ''}`;
  setStatus('读取本地数据库…');
  try {
    const res = await fetch(url);
    if (!res.ok) {
      setStatus('❌ ' + formatError(await res.json().catch(() => null)), true);
      return;
    }
    const data = await res.json();
    renderDistribution('byCategory', data.by_category);
    renderDistribution('byPlatform', data.by_platform);
    renderDistribution('bySentiment', data.by_sentiment);
    renderList(data.items);
    setStatus(`本地共 ${data.total} 条`);
  } catch (e) {
    setStatus('❌ ' + e.message, true);
  }
}

async function runSearch() {
  const keyword = document.getElementById('keyword').value.trim();
  if (!keyword) return alert('请输入关键词');
  const platforms = selectedPlatforms();
  if (!platforms.length) return alert('至少选择一个平台');
  const days = parseInt(document.getElementById('days').value || '365');
  const minLikes = parseInt(document.getElementById('minLikes').value || '0');
  setStatus(`抓取中… 平台: ${platforms.join(', ')}（可能需要几十秒到几分钟）`);
  try {
    const res = await fetch('/api/search', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({keyword, days, min_likes: minLikes, platforms}),
    });
    if (!res.ok) {
      const payload = await res.json().catch(() => null);
      setStatus('❌ ' + formatError(payload), true);
      return;
    }
    const data = await res.json();
    setStatus(`✔ 抓到 ${data.fetched} 条，正在加载…`);
    await loadExisting();
  } catch (e) {
    setStatus('❌ ' + e.message, true);
  }
}

document.getElementById('searchBtn').addEventListener('click', runSearch);
document.getElementById('loadBtn').addEventListener('click', loadExisting);
document.getElementById('keyword').addEventListener('keydown', e => { if (e.key === 'Enter') loadExisting(); });

loadPlatforms();
loadExisting();
</script>
</body>
</html>
"""
