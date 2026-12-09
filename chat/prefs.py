"""设置持久化。"""

from __future__ import annotations

import json
from pathlib import Path

PREFS_PATH = Path(__file__).resolve().parent / "prefs.json"

DEFAULTS: dict = {
    "provider": None,  # None 表示用 config.json 的默认 provider
    "rag": True,
    "show_refs": True,
    "style": "mixed",  # classical / mixed / vernacular
    "script": "simp",  # simp / trad
    "review": "compare",  # off / on / compare
}


def load() -> dict:
    prefs = dict(DEFAULTS)
    if not PREFS_PATH.exists():
        return prefs
    try:
        data = json.loads(PREFS_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return prefs
    if isinstance(data, dict):
        prefs.update({k: v for k, v in data.items() if k in DEFAULTS})
    return prefs


def save(prefs: dict) -> None:
    PREFS_PATH.write_text(
        json.dumps(prefs, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
