"""导出：M1 只落 entity.json，后续扩展分类目录与 manifest。"""

from __future__ import annotations

import json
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


def list_collected() -> list[Path]:
    if not OUT_DIR.exists():
        return []
    return sorted(p.name for p in OUT_DIR.iterdir() if (p / "entity.json").exists())
