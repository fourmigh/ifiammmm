"""本地语料缓存。

目录结构：
    corpus/
      wikisource/
        _index.json
        宋史/卷338.txt
        论语/学而.txt

约定：
- 语料库存「整篇/整卷」原文（公共资源，跨人物复用）
- 人物结果目录（out/）只放提取出的列传或片段
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from src.config import CORPUS_DIR

WIKISOURCE_DIR = CORPUS_DIR / "wikisource"
INDEX_NAME = "_index.json"
_INVALID_CHARS = '<>:"|?*'


def _safe_parts(title: str) -> list[str]:
    parts: list[str] = []
    for raw in str(title).replace("\\", "/").split("/"):
        raw = raw.strip()
        if not raw or raw in (".", ".."):
            continue
        for ch in _INVALID_CHARS:
            raw = raw.replace(ch, "_")
        parts.append(raw)
    return parts


def path_for(title: str) -> Path:
    parts = _safe_parts(title)
    if not parts:
        raise ValueError("标题为空或非法")
    base = WIKISOURCE_DIR.joinpath(*parts)
    return base.parent / (base.name + ".txt")


def _index_path() -> Path:
    return WIKISOURCE_DIR / INDEX_NAME


def _load_index() -> dict:
    p = _index_path()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_index(index: dict) -> None:
    WIKISOURCE_DIR.mkdir(parents=True, exist_ok=True)
    _index_path().write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def is_cached(title: str) -> bool:
    try:
        return path_for(title).exists()
    except ValueError:
        return False


def load_page(title: str) -> str | None:
    try:
        p = path_for(title)
    except ValueError:
        return None
    if not p.exists():
        return None
    return p.read_text(encoding="utf-8")


def save_page(title: str, text: str, *, source: str = "wikisource") -> Path:
    p = path_for(title)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")

    try:
        rel = str(p.relative_to(CORPUS_DIR))
    except ValueError:
        rel = str(p)

    index = _load_index()
    index[title] = {
        "chars": len(text),
        "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": source,
        "path": rel,
    }
    _save_index(index)
    return p


def list_cached() -> list[dict]:
    index = _load_index()
    rows = [{"title": title, **meta} for title, meta in index.items()]
    rows.sort(key=lambda r: str(r.get("saved_at", "")), reverse=True)
    return rows


def stats() -> dict:
    index = _load_index()
    return {
        "count": len(index),
        "chars": sum(int(v.get("chars", 0) or 0) for v in index.values()),
        "dir": str(WIKISOURCE_DIR),
    }
