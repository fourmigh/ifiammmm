"""野史收集：从殆知阁的志存记录、子部笔记中检索人物记载。

数据来源：
    史藏/志存记录（857 部笔记、杂史）
    子藏/笔记（863 部）
    史藏/别史、史藏/传记

做法：
    1. 用全文索引检索人名
    2. 对命中的文档读取原文，提取包含人名/代称的段落
    3. 按书合并，交给 export 落盘
"""

from __future__ import annotations

from pathlib import Path

from src import extract, index
from src.entity import Entity

# 属于野史的目录标记
UNOFFICIAL_MARKERS = (
    "史藏/志存记录",
    "子藏/笔记",
    "史藏/别史",
    "史藏/传记",
)


def is_unofficial(chapter: str) -> bool:
    text = chapter or ""
    return any(marker in text for marker in UNOFFICIAL_MARKERS)


def _names_of(entity: Entity) -> list[str]:
    """野史检索用严格名称：姓名 + 字，避免「苏公」「文忠」这类通用代称。"""
    names = [entity.name] if entity.name else []
    for typ, value in entity.aliases:
        if typ == "字" and value:
            names.append(value)
            break
    return names


def collect(
    entity: Entity,
    names: list[str] | None = None,
    *,
    per_book: int = 20,
    max_books: int = 40,
    search_limit: int = 600,
) -> dict[str, list[str]]:
    """返回 {书名: [段落, ...]}。"""
    if not index.stats().get("exists"):
        return {}

    targets = names or _names_of(entity)
    docs = index.search_docs(entity.name, limit=search_limit)
    grouped: dict[str, list[str]] = {}

    for doc in docs:
        if doc["source"] != "daizhige":
            continue
        if not is_unofficial(doc["chapter"]):
            continue

        try:
            text = Path(doc["path"]).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        snippets = extract.extract_mentions(
            text, entity, names=targets, limit=per_book
        )
        if not snippets:
            continue

        grouped.setdefault(doc["book"], []).extend(snippets)

        if len(grouped) >= max_books:
            break

    return grouped
