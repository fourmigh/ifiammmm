"""导出 RAG 格式（JSONL）。

每条记录是一段可独立检索的文本块，带完整元数据：

    {"id": "...", "person": "苏轼", "type": "official",
     "role": "biography", "source": "wikisource",
     "book": "宋史", "chapter": "卷338", "chunk": 0,
     "chars": 612, "text": "……"}

按行合并到约 700 字一块，避免整本 100 万字塞成一条。
"""

from __future__ import annotations

import json
import re
import warnings
from pathlib import Path

from src.config import OUT_DIR
from src.export import list_collected, person_dir

warnings.filterwarnings("ignore", category=UserWarning)

try:
    from zhconv import convert as _zh_convert
except ImportError:
    _zh_convert = None

EXPORT_DIR = OUT_DIR.parent / "exports"
MAX_CHARS = 700
_SECTION = re.compile(r"【(卷[^】]*)】")
_SECTION_SPLIT = re.compile(r"(?=【卷[^】]*】)")

VARIANTS = {
    "original": ("", None),
    "simplified": ("-简体", "zh-cn"),
    "both": ("", None),
}


def _simplify(text: str) -> str:
    if _zh_convert is None:
        return text
    return _zh_convert(text, "zh-cn")


def _load_manifest(folder: Path) -> dict:
    path = folder / "manifest.json"
    if not path.exists():
        return {"entries": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"entries": []}
    return data if isinstance(data, dict) else {"entries": []}


def _chunk_lines(text: str, max_chars: int) -> list[str]:
    raw = [line.strip() for line in text.splitlines() if line.strip()]

    # 超长行直接按长度硬切（古籍常有整段无标点的情况）
    lines: list[str] = []
    for line in raw:
        if len(line) <= max_chars:
            lines.append(line)
        else:
            for i in range(0, len(line), max_chars):
                part = line[i : i + max_chars].strip()
                if part:
                    lines.append(part)

    chunks: list[str] = []
    buffer: list[str] = []
    size = 0

    for line in lines:
        if buffer and size + len(line) > max_chars:
            merged = "\n".join(buffer)
            if len(merged) >= 20:
                chunks.append(merged)
            buffer = []
            size = 0
        buffer.append(line)
        size += len(line)

    if buffer:
        merged = "\n".join(buffer)
        if len(merged) >= 20:
            chunks.append(merged)

    return chunks


_NOTE_SPLIT = re.compile(r"(?=〔\d+〕)")


def chunk_text(text: str, max_chars: int = MAX_CHARS) -> list[tuple[str, str]]:
    """把正文切成 (卷标记, 文本块) 列表。

    旁及文件按「【卷X】」分卷，每卷单独切块，避免不同卷混在一起。
    野史/注文按「〔N〕」分条，每条单独切块，避免多条注被合并。
    """
    if "【卷" in text:
        parts = _SECTION_SPLIT.split(text)
    else:
        parts = [text]

    chunks: list[tuple[str, str]] = []
    for part in parts:
        part = part.strip()
        if not part:
            continue

        section = ""
        match = _SECTION.match(part)
        if match:
            section = match.group(1)
            part = part[match.end() :].strip()

        items = _NOTE_SPLIT.split(part) if "〔" in part else [part]
        for item in items:
            item = item.strip()
            if not item:
                continue
            for chunk in _chunk_lines(item, max_chars):
                chunks.append((section, chunk))
    return chunks


def _write_person(
    name: str,
    folder: Path,
    manifest: dict,
    out_path: Path,
    transform=None,
    script: str = "trad",
) -> int:
    count = 0
    with out_path.open("w", encoding="utf-8") as writer:
        for entry in manifest.get("entries", []):
            rel = entry.get("path", "")
            if not rel:
                continue
            source_path = folder / rel
            if not source_path.exists():
                continue

            text = source_path.read_text(encoding="utf-8", errors="ignore")
            if transform is not None:
                text = transform(text)

            for index, (section, chunk) in enumerate(chunk_text(text)):
                record = {
                    "id": f"{name}:{entry.get('id', '').replace(':', '_')}:{index}",
                    "person": name,
                    "script": script,
                    "type": entry.get("type", ""),
                    "role": entry.get("role", ""),
                    "source": entry.get("source", ""),
                    "book": entry.get("book", ""),
                    "chapter": entry.get("chapter", "") or section,
                    "section": section,
                    "file": rel,
                    "chunk": index,
                    "chars": len(chunk),
                    "text": chunk,
                }
                writer.write(json.dumps(record, ensure_ascii=False) + "\n")
                count += 1
    return count


def export_person(
    name: str, *, variant: str = "both", out_dir: Path | None = None
) -> dict:
    """导出单个人物。

    variant: original（繁体原文）/ simplified（简体）/ both（各一份）
    """
    folder = person_dir(name)
    if not folder.exists():
        return {"person": name, "files": [], "chunks": 0}

    target_dir = out_dir or EXPORT_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    manifest = _load_manifest(folder)

    plans: list[tuple[str, object, str]] = []
    if variant in ("original", "both"):
        plans.append(("-繁体", None, "trad"))
    if variant in ("simplified", "both"):
        plans.append(("-简体", _simplify, "simp"))

    files: list[dict] = []
    total = 0
    for suffix, transform, script in plans:
        out_path = target_dir / f"{name}{suffix}.jsonl"
        chunks = _write_person(
            name, folder, manifest, out_path, transform, script
        )
        files.append({"path": out_path, "chunks": chunks})
        total += chunks

    return {"person": name, "files": files, "chunks": total}


def export_all(out_dir: Path | None = None, *, variant: str = "both") -> list[dict]:
    """导出所有已收集人物。"""
    return [
        export_person(name, variant=variant, out_dir=out_dir)
        for name in list_collected()
    ]
