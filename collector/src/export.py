"""导出：人物实体、正史列传、manifest。"""

from __future__ import annotations

import json
import time
from pathlib import Path

from src.config import OUT_DIR
from src.entity import Entity


def person_dir(name: str) -> Path:
    return OUT_DIR / name


def save_entity(ent: Entity) -> Path:
    folder = person_dir(ent.name)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "entity.json"
    path.write_text(
        json.dumps(ent.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def save_official(ent: Entity, title: str, text: str) -> Path:
    """保存一篇正史本传/本纪，如 01_正史/本传/宋史-卷338-蘇軾.txt。"""
    folder = person_dir(ent.name) / "01_正史" / "本传"
    folder.mkdir(parents=True, exist_ok=True)

    book, _, chapter = title.partition("/")
    chapter = chapter or "全"
    filename = f"{book}-{chapter}-{ent.name}.txt"
    path = folder / filename
    path.write_text(text.rstrip() + "\n", encoding="utf-8")
    return path


def save_mentions(ent: Entity, book: str, items: list[dict]) -> Path:
    """按书合并正史旁及，如 01_正史/旁及/三國志-曹操.txt。"""
    folder = person_dir(ent.name) / "01_正史" / "旁及"
    folder.mkdir(parents=True, exist_ok=True)

    filename = f"{book}-{ent.name}.txt"
    blocks: list[str] = []
    for item in items:
        chapter = item.get("chapter") or "全"
        blocks.append(f"【{chapter}】")
        blocks.append("")
        for i, snippet in enumerate(item.get("snippets", []), 1):
            blocks.append(f"〔{i}〕")
            blocks.append(snippet)
            blocks.append("")

    path = folder / filename
    path.write_text("\n".join(blocks).rstrip() + "\n", encoding="utf-8")
    return path


def manifest_path(ent: Entity) -> Path:
    return person_dir(ent.name) / "manifest.json"


def load_manifest(ent: Entity) -> dict:
    p = manifest_path(ent)
    if not p.exists():
        return {"person": ent.name, "entries": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"person": ent.name, "entries": []}
    data.setdefault("entries", [])
    data.setdefault("person", ent.name)
    return data


def add_entries(ent: Entity, entries: list[dict]) -> Path:
    """把条目并入 manifest（同 id 覆盖）。"""
    data = load_manifest(ent)
    existing = {e.get("id"): e for e in data["entries"]}
    for entry in entries:
        existing[entry.get("id")] = entry
    data["entries"] = sorted(existing.values(), key=lambda e: str(e.get("id")))
    data["person"] = ent.name
    data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")

    p = manifest_path(ent)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def list_collected() -> list[str]:
    if not OUT_DIR.exists():
        return []
    return sorted(p.name for p in OUT_DIR.iterdir() if (p / "entity.json").exists())
