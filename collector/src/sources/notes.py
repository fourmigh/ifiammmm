"""注文收集：从殆知阁正史中提取人物相关的注（如裴松之注）。

殆知阁的《三国志》是四库全书带裴注的版本，注文用【】包裹。
本模块按人物名、字、庙号、谥号检索注文，供 chat 层引用。
"""

from __future__ import annotations

import re
import warnings
from pathlib import Path

warnings.filterwarnings("ignore", category=UserWarning)

try:
    from zhconv import convert as _zh
except ImportError:
    _zh = None

from src.config import CORPUS_DIR
from src.entity import Entity
from src.locate import epithets_of

HISTORY_DIR = CORPUS_DIR / "daizhige" / "史藏" / "正史"

# 个别史书的含注本文件名与书名不同
NOTE_BOOK_ALIASES = {
    "史記": "史记集解三家注索隐正义",
    "史记": "史记集解三家注索隐正义",
}

_NOTE_RE = re.compile(r"【([^【】]{10,})】")
MAX_NOTES = 300


def normalize(text: str) -> str:
    if _zh is None or not text:
        return text
    return _zh(text, "zh-cn")


def find_book(book: str) -> Path | None:
    """在殆知阁正史目录找含注的该书文件。"""
    name = normalize(book)
    candidate = HISTORY_DIR / f"{name}.txt"
    if candidate.exists():
        return candidate

    alias = NOTE_BOOK_ALIASES.get(book) or NOTE_BOOK_ALIASES.get(name)
    if alias:
        alt = HISTORY_DIR / f"{alias}.txt"
        if alt.exists():
            return alt
    return None


def extract_notes(text: str, names: list[str]) -> list[str]:
    """提取包含人物名/字/庙号/谥号的【注】。"""
    targets = [n for n in names if n and len(n) >= 2]
    if not targets:
        return []

    notes: list[str] = []
    seen: set[str] = set()
    for match in _NOTE_RE.finditer(text):
        content = match.group(1).strip()
        if not content or content in seen:
            continue
        if not any(t in content for t in targets):
            continue
        seen.add(content)
        notes.append(content)
        if len(notes) >= MAX_NOTES:
            break
    return notes


def collect(entity: Entity) -> dict[str, list[str]]:
    """按人物已收集的正史，逐书提取注文。"""
    from src.export import load_manifest

    data = load_manifest(entity)
    books = {
        str(e.get("book", ""))
        for e in data.get("entries", [])
        if e.get("type") == "official" and e.get("book")
    }
    if not books:
        return {}

    names = epithets_of(entity)
    result: dict[str, list[str]] = {}
    for book in sorted(books):
        path = find_book(book)
        if path is None:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        items = extract_notes(text, names)
        if items:
            result[book] = items
    return result
