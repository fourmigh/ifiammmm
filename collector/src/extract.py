"""从整卷文本中提取某人的记载。

- extract_biography: 本传 / 本纪（整篇）
- extract_mentions:  旁及记载（只含提到该人物的句子/段落）

维基文库的史书按「== 人名 ==」分节；没有分节时，
退化为用「姓名，字XX」或「姓X，諱Y」的开头定位。
"""

from __future__ import annotations

import re

from src.entity import Entity

_HEADER = re.compile(r"^\s*={2,}\s*(.+?)\s*={2,}\s*$")

# 「二王通好」「三王通好」这类并非人名，前一个字是数词时跳过
_SKIP_PREV = set("一二三四五六七八九十两几数")


def _level(line: str) -> int:
    return line.count("=") // 2


def valid_occurrence(text: str, name: str) -> bool:
    """判断文本中是否有「像人名」的匹配，排除「二王通好」这类巧合。"""
    if not name:
        return False
    start = 0
    while True:
        idx = text.find(name, start)
        if idx < 0:
            return False
        prev = text[idx - 1] if idx > 0 else ""
        if prev not in _SKIP_PREV:
            return True
        start = idx + 1


def _zi_of(entity: Entity) -> str:
    for typ, value in entity.aliases:
        if typ == "字" and value:
            return value
    return ""


def extract_biography(text: str, entity: Entity) -> str:
    if not text:
        return ""

    name = entity.name
    lines = text.splitlines()

    # 1) 优先按「== 人名 ==」分节切
    start: int | None = None
    level = 0
    for i, line in enumerate(lines):
        m = _HEADER.match(line)
        if m and name in m.group(1):
            start = i
            level = _level(line)
            break

    if start is not None:
        end = len(lines)
        for j in range(start + 1, len(lines)):
            if _HEADER.match(lines[j]) and _level(lines[j]) <= level:
                end = j
                break
        section = lines[start:end]
        # 去掉重复的分节标题（文件名里已有卷次与人名）
        if section and _HEADER.match(section[0]):
            section = section[1:]
        return "\n".join(section).strip()

    # 2) 本纪格式：「姓X，諱Y」（如《三国志·武帝纪》）
    if len(name) >= 2:
        surname, given = name[0], name[1:]
        for pattern in (f"姓{surname}，諱{given}", f"姓{surname}諱{given}"):
            idx = text.find(pattern)
            if idx >= 0:
                para_start = text.rfind("\n\n", 0, idx)
                body_start = para_start + 2 if para_start >= 0 else 0
                # 本纪通常整卷即该人记载，取到卷末
                return text[body_start:].strip()

    # 3) 无分节且非本纪：按「姓名，字XX」定位
    zi = _zi_of(entity)
    idx = -1
    if zi:
        for candidate in (f"{name}，字{zi}", f"{name}字{zi}"):
            idx = text.find(candidate)
            if idx >= 0:
                break
    if idx < 0:
        idx = text.find(name)
    if idx < 0:
        return ""

    para_start = text.rfind("\n\n", 0, idx)
    start = para_start + 2 if para_start >= 0 else 0

    # 下一个"某某，字"或"某某字"当作下一篇的开头
    tail = text[idx + len(name) :]
    m = re.search(r"\n\s*\n\s*[^\n，。]{1,12}[，,]?字[\u4e00-\u9fff]{1,3}", tail)
    end = idx + len(name) + m.start() if m else len(text)
    return text[start:end].strip()


def extract_mentions(
    text: str, entity: Entity, names: list[str] | None = None, limit: int = 50
) -> list[str]:
    """提取旁及段落：包含人名或代称的行，相邻命中行合并。"""
    if not text:
        return []

    targets = [n for n in (names or [entity.name]) if n]
    if not targets:
        return []

    def matched(line: str) -> bool:
        return any(valid_occurrence(line, target) for target in targets)

    lines = [line.strip() for line in text.splitlines()]

    snippets: list[str] = []
    i = 0
    while i < len(lines):
        if not lines[i] or not matched(lines[i]):
            i += 1
            continue

        block = [lines[i]]
        j = i + 1
        while j < len(lines) and lines[j] and matched(lines[j]) and len(block) < 3:
            block.append(lines[j])
            j += 1

        snippets.append("\n".join(block))
        i = j

        if len(snippets) >= limit:
            break

    return snippets
