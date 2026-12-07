"""作品定位：按 CBDB 的著作名匹配殆知阁「四库别集」。

CBDB 的 PersonTexts 给出某人写过哪些书（只有书名，没有正文）。
殆知阁的四库别集按书名存整部文集，可以直接对上。

匹配规则：
    1. 去掉「全集 / 文集 / 集 / 诗 / 词」等后缀再比
    2. 繁简归一后再比
    3. 完全相等 > 互相包含 > 尾部包含
"""

from __future__ import annotations

import re
import warnings
from pathlib import Path

from src.config import CORPUS_DIR
from src.entity import Entity

warnings.filterwarnings("ignore", category=UserWarning)

try:
    from zhconv import convert as _zh_convert
except ImportError:
    _zh_convert = None

COLLECTION_DIR = CORPUS_DIR / "daizhige" / "集藏" / "四库别集"
ANTHOLOGY_DIR = CORPUS_DIR / "daizhige" / "诗藏" / "诗集"
# 总集缓存：不放在 git 工作树里，避免 daizhige 重新 sparse-checkout 时被清掉
ANTHOLOGY_CACHE = CORPUS_DIR / "anthology"

# 总集：一本书里收多家文集，需要按「XX集」切分
ANTHOLOGIES: dict[str, Path] = {
    "汉魏六朝百三家集": ANTHOLOGY_CACHE / "汉魏六朝百三家集.txt",
}

# CBDB 姓名与总集家名对不上时的手工映射
PERSON_WORK_NAMES: dict[str, list[str]] = {
    "曹操": ["魏武帝集"],
}

_SUFFIXES = [
    "全集",
    "文集",
    "诗集",
    "詞集",
    "词集",
    "集",
    "詩集",
    "詩",
    "诗",
    "詞",
    "词",
    "稿",
    "鈔",
    "钞",
    "遺文",
    "遗文",
    "外集",
    "別集",
    "别集",
]

_PAREN = re.compile(r"[（(][^）)]*[）)]")


def normalize(text: str) -> str:
    if _zh_convert is None or not text:
        return text
    return _zh_convert(text, "zh-cn")


def _strip_suffix(name: str) -> str:
    for suffix in _SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix) + 1:
            return name[: -len(suffix)]
    return name


def _titles_of(entity: Entity) -> list[str]:
    titles: list[str] = []
    for raw in entity.texts:
        clean = _PAREN.sub("", raw).strip()
        if not clean:
            continue
        titles.append(normalize(clean))
    return titles


def _clean(name: str) -> str:
    """去括号（作者名）、去「先生」、去书名后缀。"""
    name = _PAREN.sub("", name)
    name = name.replace("先生", "")
    return _strip_suffix(name)


_COLLECTION_LINE = re.compile(r"^([\u4e00-\u9fff]{1,12}集)(题词)?$")
_ANTHOLOGY_TITLE = "汉魏六朝百三家集"


def _is_collection_mark(lines: list[str], index: int) -> bool:
    """判断某一行是否为总集中的「XX集」/「XX集题词」标题。"""
    prev = [lines[j].strip() for j in range(max(0, index - 4), index)]
    if any(_ANTHOLOGY_TITLE in line for line in prev):
        return True
    return any("张溥" in line for line in prev)


def _iter_collection_sections(text: str):
    """按「XX集题词」「XX集」切总集，产出 (家名, 是否题词段, 行列表)。"""
    lines = text.splitlines()
    marks: list[tuple[int, str, bool]] = []
    for i, line in enumerate(lines):
        match = _COLLECTION_LINE.match(line.strip())
        if not match:
            continue
        name = match.group(1)
        if name == _ANTHOLOGY_TITLE or not _is_collection_mark(lines, i):
            continue
        marks.append((i, name, bool(match.group(2))))

    for n, (start, name, is_preface) in enumerate(marks):
        end = marks[n + 1][0] if n + 1 < len(marks) else len(lines)
        block = lines[start:end]
        # 去掉段尾属于下一卷的页眉（卷号、钦定四库全书、张溥辑）
        while block:
            tail = block[-1].strip()
            if (
                not tail
                or tail.startswith(_ANTHOLOGY_TITLE + "巻")
                or tail == "钦定四库全书"
                or ("张溥" in tail and tail.endswith("辑"))
            ):
                block.pop()
                continue
            break
        yield name, is_preface, block


_anthology_parts: dict[Path, list[str]] = {}


def anthology_parts(path: Path) -> list[str]:
    """列出总集中的家名（去重，保持出现顺序）。"""
    if path in _anthology_parts:
        return _anthology_parts[path]
    if not path.is_file():
        _anthology_parts[path] = []
        return []

    text = path.read_text(encoding="utf-8", errors="replace")
    names: list[str] = []
    for name, _, _ in _iter_collection_sections(text):
        if name not in names:
            names.append(name)
    _anthology_parts[path] = names
    return names


def extract_collection(path: Path, name: str) -> str | None:
    """从总集中取出某一家文集（题词 + 目录 + 正文）。"""
    if not path.is_file():
        return None

    text = path.read_text(encoding="utf-8", errors="replace")
    blocks: list[str] = []
    for part_name, _, lines in _iter_collection_sections(text):
        if part_name == name:
            blocks.append("\n".join(lines).strip())

    if not blocks:
        return None
    return "\n\n".join(blocks).strip() + "\n"


_AUTHOR = re.compile(r"[（(]([^）)]*)[）)]")
_EPITHET_TYPES = (
    "室名、別號",
    "室名、别号",
    "封爵",
    "廟號",
    "庙号",
    "諡號",
    "谥号",
)


def _score(
    stem: str, titles: list[str], entity_name: str = "", epithets: list[str] | None = None
) -> int:
    # 文件名带作者（如「文忠集（宋欧阳修）」）时，作者必须对得上，否则排除
    authors = _AUTHOR.findall(stem)
    if authors:
        if not any(entity_name and entity_name in author for author in authors):
            return 0
        return 3

    stem_base = _clean(stem)
    best = 0

    for title in titles:
        base = _clean(title)
        if not base:
            continue
        if stem_base == base:
            best = max(best, 3)
        elif min(len(base), len(stem_base)) >= 3 and (
            base in stem_base or stem_base in base
        ):
            best = max(best, 2)

    # 文件名直接含人物名
    if entity_name and entity_name in stem:
        best = max(best, 2)

    # 含别号（如「王荆公诗注」里的「荆公」）
    for epithet in epithets or []:
        if len(epithet) >= 2 and epithet in stem:
            best = max(best, 2)

    return best


def find_works(entity: Entity, *, min_score: int = 2, limit: int = 20) -> list[dict]:
    """在四库别集和总集中查找该人物的著作。

    返回 [{title, path, score}]；总集里的条目额外带 part / anthology。
    """
    titles = _titles_of(entity)
    hints = [normalize(name) for name in PERSON_WORK_NAMES.get(entity.name, [])]
    candidates = titles + hints

    name = normalize(entity.name)
    epithets: list[str] = []
    for typ, value in entity.aliases:
        if typ not in _EPITHET_TYPES or not value:
            continue
        normalized = normalize(value)
        # 庙号、谥号常只有两字（太祖、武帝），太泛，容易误配
        if typ in ("廟號", "庙号", "諡號", "谥号") and len(normalized) < 3:
            continue
        epithets.append(normalized)

    results: list[dict] = []

    # 单行本文集
    if COLLECTION_DIR.exists():
        for path in COLLECTION_DIR.glob("*.txt"):
            stem = normalize(path.stem)
            score = _score(stem, candidates, name, epithets)
            if score >= min_score:
                results.append({"title": path.stem, "path": path, "score": score})

    # 总集里的单家文集
    for anthology, path in ANTHOLOGIES.items():
        for part in anthology_parts(path):
            score = _score(normalize(part), candidates, name, epithets)
            if score >= min_score:
                results.append(
                    {
                        "title": part,
                        "path": path,
                        "part": part,
                        "anthology": anthology,
                        "score": score,
                    }
                )

    results.sort(key=lambda r: (-r["score"], r["title"]))
    return results[:limit]
