"""SQLite 存储：CBDB 人物缓存（M1），后续扩展全文索引。"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from src.config import DATA_DIR, DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS cbdb_cache (
    person_id  TEXT PRIMARY KEY,
    payload    TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cbdb_name_cache (
    name       TEXT PRIMARY KEY,
    ids        TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path: Path | None = None) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.path = path or DB_PATH
        self.conn = sqlite3.connect(str(self.path))
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ---- 姓名 → 候选 ID 列表 ----
    def get_ids(self, name: str) -> list[int] | None:
        row = self.conn.execute(
            "SELECT ids FROM cbdb_name_cache WHERE name = ?", (name,)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def put_ids(self, name: str, ids: list[int]) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO cbdb_name_cache(name, ids, fetched_at) VALUES (?,?,?)",
            (name, json.dumps(ids), _now()),
        )
        self.conn.commit()

    # ---- 人物详情 ----
    def get_person(self, person_id: int | str) -> dict | None:
        row = self.conn.execute(
            "SELECT payload FROM cbdb_cache WHERE person_id = ?", (str(person_id),)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def put_person(self, person_id: int | str, payload: dict) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO cbdb_cache(person_id, payload, fetched_at) VALUES (?,?,?)",
            (str(person_id), json.dumps(payload, ensure_ascii=False), _now()),
        )
        self.conn.commit()

    def count_people(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) FROM cbdb_cache").fetchone()
        return int(row[0]) if row else 0


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")
