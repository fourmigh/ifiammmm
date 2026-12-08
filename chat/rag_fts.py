"""FTS5 关键词检索。

向量检索在 CPU 上太慢（bge-m3 约 12 秒/块），改用逐字索引 + jieba 关键词。

索引：正文逐字空格化（"苏轼" → "苏 轼"），旁及按卷切块。
查询：jieba 分词后取多字词，OR 匹配。
"""

from __future__ import annotations

import json
import sqlite3
import warnings
from pathlib import Path

warnings.filterwarnings("ignore", category=UserWarning)

try:
    import jieba
except ImportError:
    jieba = None

try:
    from zhconv import convert as _zh
except ImportError:
    _zh = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (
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
    text     TEXT
);
CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(body);
CREATE INDEX IF NOT EXISTS idx_docs_person ON docs(person);
"""

STOPWORDS = {
    "怎么", "什么", "如何", "为什么", "为何", "是否", "可否", "可以", "请问",
    "告诉", "一下", "这个", "那个", "我们", "你们", "他们", "自己", "以及",
    "或者", "还是", "就是", "因为", "所以", "一些", "这些", "那些", "知道",
    "觉得", "认为", "心里", "想法", "看法", "时候", "当时", "后来", "现在",
}

# 来源角色权重（越大越靠前）
ROLE_BOOST = {
    "biography": 2.5,
    "work": 1.5,
    "note": 1.0,
    "unofficial": 0.5,
    "mention": 0.0,
}


def normalize(text: str) -> str:
    if _zh is None or not text:
        return text
    return _zh(text, "zh-cn")


def char_tokens(text: str) -> str:
    return " ".join(ch for ch in normalize(text) if not ch.isspace())


def _expand(words: list[str]) -> list[str]:
    """长词补 2 字子串，缓解「东坡肉」这类整词匹配不到的问题。"""
    out: list[str] = []
    for word in words:
        if word not in out:
            out.append(word)
        if len(word) >= 3:
            for i in range(len(word) - 1):
                sub = word[i : i + 2]
                if sub not in out:
                    out.append(sub)
    return out


def keywords(query: str) -> list[str]:
    text = normalize(query)
    if jieba is None:
        return [text] if text else []
    words = [w.strip() for w in jieba.cut(text)]
    result = []
    for word in words:
        if len(word) < 2:
            continue
        if word in STOPWORDS:
            continue
        if word not in result:
            result.append(word)
    return result


class FtsIndex:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.executescript(SCHEMA)
        return conn

    def build(self, jsonl_path: Path, *, on_progress=None) -> dict:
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
            conn.execute("DELETE FROM docs")
            conn.execute("DELETE FROM docs_fts")
            conn.commit()

            total = len(records)
            for i, record in enumerate(records, 1):
                text = record.get("text", "")
                conn.execute(
                    "INSERT INTO docs"
                    "(person,type,role,book,chapter,section,script,chunk,chars,text)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        record.get("person", ""),
                        record.get("type", ""),
                        record.get("role", ""),
                        record.get("book", ""),
                        record.get("chapter", ""),
                        record.get("section", ""),
                        record.get("script", ""),
                        record.get("chunk", 0),
                        len(text),
                        text,
                    ),
                )
                doc_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
                conn.execute(
                    "INSERT INTO docs_fts(rowid, body) VALUES (?, ?)",
                    (doc_id, char_tokens(text)),
                )
                if i % 200 == 0:
                    conn.commit()
                    if on_progress:
                        on_progress(i, total)

            conn.commit()
            conn.execute("INSERT INTO docs_fts(docs_fts) VALUES('optimize')")
            conn.commit()
            return {"chunks": total, "db": str(self.db_path)}
        finally:
            conn.close()

    def search(
        self, query: str, *, top_k: int = 5, person: str | None = None
    ) -> list[dict]:
        words = keywords(query)
        if not words:
            return []

        conn = self._connect()
        try:
            rows = self._run(conn, words, top_k, person, " AND ")
            if not rows:
                # 先用长词精准匹配，避免「有人」「栽赃」这类泛词引入噪音
                long_words = [w for w in words if len(w) >= 3]
                if long_words:
                    rows = self._run(conn, long_words, top_k, person, " OR ")
            if not rows:
                rows = self._run(conn, _expand(words), top_k, person, " OR ")
        finally:
            conn.close()

        results = []
        seen_books: set[str] = set()
        for row in rows:
            book = row[3]
            if book in seen_books:
                continue
            seen_books.add(book)
            results.append(
                {
                    "person": row[0],
                    "type": row[1],
                    "role": row[2],
                    "book": book,
                    "chapter": row[4],
                    "section": row[5],
                    "chunk": row[6],
                    "text": row[7],
                    "snippet": row[8],
                    "score": round(-row[9], 3),
                }
            )
            if len(results) >= top_k:
                break
        return results

    def _run(
        self,
        conn: sqlite3.Connection,
        words: list[str],
        top_k: int,
        person: str | None,
        operator: str,
    ) -> list:
        match = operator.join(f'"{char_tokens(w)}"' for w in words if w)
        if not match:
            return []

        sql = (
            "SELECT d.person,d.type,d.role,d.book,d.chapter,d.section,d.chunk,d.text,"
            " snippet(docs_fts,0,'【','】','…',30), bm25(docs_fts)"
            " FROM docs_fts f JOIN docs d ON d.id = f.rowid"
            " WHERE docs_fts MATCH ?"
        )
        params: list = [match]
        if person:
            sql += " AND d.person = ?"
            params.append(person)

        sql += (
            " ORDER BY (bm25(docs_fts) - CASE d.role"
            "   WHEN 'biography' THEN ?"
            "   WHEN 'work' THEN ?"
            "   WHEN 'unofficial' THEN ?"
            "   ELSE 0 END)"
            " LIMIT ?"
        )
        params.extend(
            [
                ROLE_BOOST["biography"],
                ROLE_BOOST["work"],
                ROLE_BOOST["unofficial"],
                max(top_k * 4, 12),
            ]
        )
        return conn.execute(sql, params).fetchall()

    def biography_chunks(
        self, *, limit: int = 2, person: str | None = None
    ) -> list[dict]:
        """取本传块，作为常驻上下文。"""
        conn = self._connect()
        try:
            sql = (
                "SELECT person,type,role,book,chapter,section,text,chunk"
                " FROM docs WHERE role = 'biography'"
            )
            params: list = []
            if person:
                sql += " AND person = ?"
                params.append(person)
            sql += " ORDER BY id LIMIT ?"
            params.append(limit)
            rows = conn.execute(sql, params).fetchall()
        except sqlite3.Error:
            return []
        finally:
            conn.close()

        return [
            {
                "person": row[0],
                "type": row[1],
                "role": row[2],
                "book": row[3],
                "chapter": row[4],
                "section": row[5],
                "text": row[6],
                "chunk": row[7],
                "score": 0.0,
            }
            for row in rows
        ]

    def stats(self) -> dict:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(chars),0) FROM docs"
            ).fetchone()
            return {"chunks": int(row[0]), "chars": int(row[1])}
        finally:
            conn.close()
