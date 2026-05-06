"""配置加载。

支持从 YAML 文件读取，并把 `${ENV_VAR}` 形式的占位符替换成环境变量。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

_ENV_PATTERN = re.compile(r"\$\{([A-Z0-9_]+)\}")


class RedditConfig(BaseModel):
    enabled: bool = False
    client_id: str = ""
    client_secret: str = ""
    user_agent: str = "hot-comments/0.1"


class YouTubeConfig(BaseModel):
    enabled: bool = False
    api_key: str = ""


class HackerNewsConfig(BaseModel):
    enabled: bool = True


class MediaCrawlerConfig(BaseModel):
    enabled: bool = False
    repo_path: str = ""
    python: str = "python3"
    platforms: list[str] = Field(default_factory=list)
    login_type: str = "qrcode"
    headless: bool = False
    save_data_option: str = "json"
    max_notes_per_keyword: int = 30
    max_comments_per_note: int = 50


class SearchDefaults(BaseModel):
    default_days: int = 365
    min_likes: int = 100
    per_platform_limit: int = 200
    concurrency: int = 4


class LLMConfig(BaseModel):
    provider: str = "anthropic"
    api_key: str = ""
    model: str = "claude-haiku-4-5-20251001"


class ClassifierConfig(BaseModel):
    mode: str = "rule"
    taxonomy_path: str = "config/taxonomy.yaml"
    hf_sentiment_model: str = "uer/roberta-base-finetuned-jd-binary-chinese"
    llm: LLMConfig = Field(default_factory=LLMConfig)


class StorageConfig(BaseModel):
    sqlite_path: str = "data/hotcomments.db"
    export_dir: str = "data/exports"


class AppConfig(BaseModel):
    reddit: RedditConfig = Field(default_factory=RedditConfig)
    youtube: YouTubeConfig = Field(default_factory=YouTubeConfig)
    hackernews: HackerNewsConfig = Field(default_factory=HackerNewsConfig)
    mediacrawler: MediaCrawlerConfig = Field(default_factory=MediaCrawlerConfig)
    search: SearchDefaults = Field(default_factory=SearchDefaults)
    classifier: ClassifierConfig = Field(default_factory=ClassifierConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV_PATTERN.sub(lambda m: os.environ.get(m.group(1), ""), value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def load_config(path: str | Path) -> AppConfig:
    p = Path(path).expanduser()
    if not p.exists():
        raise FileNotFoundError(f"config not found: {p}")
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return AppConfig.model_validate(_expand_env(raw))


def load_config_or_default(path: str | Path | None) -> AppConfig:
    """配置文件不存在时返回默认配置（仅 HN 可用）。"""
    if path is None:
        return AppConfig()
    p = Path(path).expanduser()
    if not p.exists():
        return AppConfig()
    return load_config(p)
