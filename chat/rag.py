"""RAG：把 collector 导出的 JSONL 向量化，按语义检索相关块。

流程：
    1. 读 exports/人物-简体.jsonl
    2. 调 Ollama 的 /v1/embeddings 批量向量化
    3. 存进 SQLite（向量用 JSON 文本存，便于调试）
    4. 检索时把问题向量化，算余弦相似度取 top-k
"""

from __future__ import annotations

import json
import math
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
    id       INTEGER PRIMARY KEY,
    person   TEXT,
    type     TEXT,
    role     TEXT,
    book     TEXT,
    chapter  TEXT,
    section  TEXT,
    script   TEXT,
    chunk    INTEGER,
    chars    INTEGER,
    text     TEXT,
    vector   TEXT
);
CREATE INDEX IF NOT EXISTS idx_chunks_person ON chunks(person);
"""


class RagError(RuntimeError):
    pass


class OllamaEmbedder:
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434/v1",
        model: str = "bge-m3-cpu",
        *,
        timeout: int = 120,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        payload = json.dumps({"model": self.model, "input": texts}).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/embeddings",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            raise RagError(f"嵌入接口 HTTP {e.code}：{e.read().decode()[:200]}") from e
        except urllib.error.URLError as e:
            raise RagError(f"无法连接嵌入服务：{e.reason}") from e

        items = data.get("data") or []
        vectors = [item.get("embedding") or [] for item in items]
        if len(vectors) != len(texts):
            raise RagError(f"返回向量数不匹配：{len(vectors)} != {len(texts)}")
        return vectors


def _normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    if norm == 0:
        return vec
    return [x / norm for x in vec]


class RagIndex:
    def __init__(self, db_path: Path, embedder: OllamaEmbedder) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.embedder = embedder

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.executescript(SCHEMA)
        return conn

    def build(
        self,
        jsonl_path: Path,
        *,
        batch: int = 16,
        on_progress=None,
    ) -> dict:
        records = []
        with Path(jsonl_path).open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

        conn = self._connect()
        try:
            conn.execute("DELETE FROM chunks")
            conn.commit()

            total = len(records)
            done = 0
            for start in range(0, total, batch):
                chunk = records[start : start + batch]
                texts = [r.get("text", "") for r in chunk]
                vectors = self.embedder.embed(texts)

                for record, vector in zip(chunk, vectors):
                    conn.execute(
                        "INSERT INTO chunks"
                        "(person, type, role, book, chapter, section, script,"
                        " chunk, chars, text, vector)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            record.get("person", ""),
                            record.get("type", ""),
                            record.get("role", ""),
                            record.get("book", ""),
                            record.get("chapter", ""),
                            record.get("section", ""),
                            record.get("script", ""),
                            record.get("chunk", 0),
                            record.get("chars", len(record.get("text", ""))),
                            record.get("text", ""),
                            json.dumps(_normalize(vector)),
                        ),
                    )
                conn.commit()
                done += len(chunk)
                if on_progress:
                    on_progress(done, total)

            count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            return {"chunks": int(count), "db": str(self.db_path)}
        finally:
            conn.close()

    def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        person: str | None = None,
    ) -> list[dict]:
        if not query.strip():
            return []

        query_vec = _normalize(self.embedder.embed([query])[0])

        conn = self._connect()
        try:
            sql = "SELECT person, type, role, book, chapter, section, text, vector FROM chunks"
            params: list = []
            if person:
                sql += " WHERE person = ?"
                params.append(person)
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()

        scored = []
        for row in rows:
            vector = json.loads(row[7])
            score = sum(a * b for a, b in zip(query_vec, vector))
            scored.append((score, row))

        scored.sort(key=lambda item: item[0], reverse=True)
        results = []
        for score, row in scored[:top_k]:
            results.append(
                {
                    "score": round(score, 4),
                    "person": row[0],
                    "type": row[1],
                    "role": row[2],
                    "book": row[3],
                    "chapter": row[4],
                    "section": row[5],
                    "text": row[6],
                }
            )
        return results

    def stats(self) -> dict:
        conn = self._connect()
        try:
            row = conn.execute("SELECT COUNT(*), COALESCE(SUM(chars),0) FROM chunks").fetchone()
            return {"chunks": int(row[0]), "chars": int(row[1])}
        finally:
            conn.close()
