"""FTS5 全文索引。

中文没有天然分词，统一采用「逐字空格化」：
    苏轼字子瞻  →  苏 轼 字 子 瞻
查询时同样把关键词拆成单字并用短语形式：

    苏轼  →  MATCH '"苏 轼"'

实测：unicode61 对中文整段失效，trigram 只支持 3 字以上，
只有「逐字 + 短语」能正确处理 2 字人名。
"""

from __future__ import annotations

import sqlite3
import time
import warnings
from pathlib import Path

from src.config import CORPUS_DIR, DB_PATH

warnings.filterwarnings("ignore", category=UserWarning)

try:
    from zhconv import convert as _zh_convert
except ImportError:  # 未安装时退化为不转换
    _zh_convert = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS corpus_doc (
    id        INTEGER PRIMARY KEY,
    source    TEXT NOT NULL,
    book      TEXT NOT NULL,
    chapter   TEXT,
    path      TEXT NOT NULL UNIQUE,
    chars     INTEGER,
    mtime     REAL
);
CREATE VIRTUAL TABLE IF NOT EXISTS corpus_fts USING fts5(body);
CREATE TABLE IF NOT EXISTS corpus_meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    db = path or DB_PATH
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db))
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def char_tokens(text: str) -> str:
    """把文本拆成以空格分隔的单字，标点也保留为独立 token。"""
    return " ".join(ch for ch in text if not ch.isspace())


def normalize(text: str) -> str:
    """繁转简，让简体查询能命中繁体语料。"""
    if _zh_convert is None or not text:
        return text
    return _zh_convert(text, "zh-cn")


def _index_text(text: str) -> str:
    return char_tokens(normalize(text))


def _iter_corpus():
    """遍历本地语料，产出 (source, book, chapter, path, text)。"""
    # 维基文库缓存
    wikisource_dir = CORPUS_DIR / "wikisource"
    if wikisource_dir.exists():
        for path in sorted(wikisource_dir.rglob("*.txt")):
            if path.name.startswith("_"):
                continue
            rel = path.relative_to(wikisource_dir)
            parts = rel.parts
            book = parts[0] if parts else path.stem
            chapter = "/".join(parts[1:]) if len(parts) > 1 else path.stem
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            yield "wikisource", book, chapter, str(path), text

    # 殆知阁
    daizhige_dir = CORPUS_DIR / "daizhige"
    if daizhige_dir.exists():
        for path in sorted(daizhige_dir.rglob("*.txt")):
            rel = path.relative_to(daizhige_dir)
            parts = rel.parts
            book = path.stem
            chapter = "/".join(parts[:-1]) if len(parts) > 1 else ""
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            yield "daizhige", book, chapter, str(path), text


def build(*, incremental: bool = False, on_progress=None) -> dict:
    """建立全量或增量索引。返回统计信息。"""
    conn = connect()
    try:
        existing: dict[str, tuple[int, float]] = {}
        if incremental:
            for doc_id, path, mtime in conn.execute(
                "SELECT id, path, mtime FROM corpus_doc"
            ):
                existing[path] = (int(doc_id), float(mtime or 0))
        else:
            conn.execute("DELETE FROM corpus_fts")
            conn.execute("DELETE FROM corpus_doc")
            conn.commit()

        seen: set[str] = set()
        added = updated = skipped = 0
        total_chars = 0

        for source, book, chapter, path, text in _iter_corpus():
            seen.add(path)
            try:
                mtime = Path(path).stat().st_mtime
            except OSError:
                mtime = 0.0

            if incremental and path in existing:
                doc_id, old_mtime = existing[path]
                if mtime <= old_mtime:
                    skipped += 1
                    continue
                conn.execute(
                    "UPDATE corpus_doc SET source=?, book=?, chapter=?, chars=?, mtime=?"
                    " WHERE id=?",
                    (source, book, chapter, len(text), mtime, doc_id),
                )
                conn.execute("DELETE FROM corpus_fts WHERE rowid=?", (doc_id,))
                conn.execute(
                    "INSERT INTO corpus_fts(rowid, body) VALUES (?, ?)",
                    (doc_id, _index_text(text)),
                )
                updated += 1
            else:
                conn.execute(
                    "INSERT INTO corpus_doc"
                    "(source, book, chapter, path, chars, mtime) VALUES (?,?,?,?,?,?)",
                    (source, book, chapter, path, len(text), mtime),
                )
                doc_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
                conn.execute(
                    "INSERT INTO corpus_fts(rowid, body) VALUES (?, ?)",
                    (doc_id, _index_text(text)),
                )
                added += 1

            total_chars += len(text)
            processed = added + updated
            if processed and processed % 50 == 0:
                conn.commit()
                if on_progress:
                    on_progress(processed)

        # 删除已不存在的文件
        removed = 0
        if incremental:
            for path, (doc_id, _) in existing.items():
                if path in seen:
                    continue
                conn.execute("DELETE FROM corpus_doc WHERE id=?", (doc_id,))
                conn.execute("DELETE FROM corpus_fts WHERE rowid=?", (doc_id,))
                removed += 1

        conn.execute(
            "INSERT OR REPLACE INTO corpus_meta(key, value) VALUES ('last_index_at', ?)",
            (time.strftime("%Y-%m-%d %H:%M:%S"),),
        )
        conn.commit()
        conn.execute("INSERT INTO corpus_fts(corpus_fts) VALUES('optimize')")
        conn.commit()

        stats_row = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(chars), 0) FROM corpus_doc"
        ).fetchone()

        return {
            "docs": int(stats_row[0]),
            "chars": int(stats_row[1]),
            "added": added,
            "updated": updated,
            "removed": removed,
            "skipped": skipped,
        }
    finally:
        conn.close()


def search(keyword: str, limit: int = 20) -> list[dict]:
    """按关键词检索，返回命中片段。"""
    key = keyword.strip()
    if not key:
        return []

    phrase = " ".join(ch for ch in normalize(key) if not ch.isspace())
    try:
        conn = connect()
    except sqlite3.Error:
        return []

    try:
        rows = conn.execute(
            """
            SELECT d.source, d.book, d.chapter, d.path,
                   snippet(corpus_fts, 0, '【', '】', '…', 40) AS snip
            FROM corpus_fts f
            JOIN corpus_doc d ON d.id = f.rowid
            WHERE corpus_fts MATCH ?
            ORDER BY rank
            LIMIT ?
            """,
            (f'"{phrase}"', limit),
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()

    return [
        {
            "source": r[0],
            "book": r[1],
            "chapter": r[2],
            "path": r[3],
            "snippet": r[4],
        }
        for r in rows
    ]


def search_docs(keyword: str, limit: int = 300) -> list[dict]:
    """检索命中的文档（按 path 去重），用于后续逐文档提取段落。"""
    key = keyword.strip()
    if not key:
        return []

    phrase = " ".join(ch for ch in normalize(key) if not ch.isspace())
    try:
        conn = connect()
    except sqlite3.Error:
        return []

    try:
        rows = conn.execute(
            """
            SELECT d.source, d.book, d.chapter, d.path
            FROM corpus_fts f
            JOIN corpus_doc d ON d.id = f.rowid
            WHERE corpus_fts MATCH ?
            ORDER BY rank
            LIMIT ?
            """,
            (f'"{phrase}"', limit),
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()

    seen: set[str] = set()
    docs: list[dict] = []
    for source, book, chapter, path in rows:
        if path in seen:
            continue
        seen.add(path)
        docs.append(
            {"source": source, "book": book, "chapter": chapter, "path": path}
        )
    return docs


def consistency() -> dict:
    """对比索引记录与本地语料文件，返回缺失/多余数量。"""
    try:
        conn = connect()
        try:
            indexed = {row[0] for row in conn.execute("SELECT path FROM corpus_doc")}
        finally:
            conn.close()
    except sqlite3.Error:
        return {"indexed": 0, "actual": 0, "missing": 0, "extra": 0, "ok": True}

    actual: set[str] = set()
    for base in (CORPUS_DIR / "daizhige", CORPUS_DIR / "wikisource"):
        if not base.exists():
            continue
        for path in base.rglob("*.txt"):
            if path.name.startswith("_"):
                continue
            actual.add(str(path))

    missing = indexed - actual
    extra = actual - indexed
    return {
        "indexed": len(indexed),
        "actual": len(actual),
        "missing": len(missing),
        "extra": len(extra),
        "ok": not missing and not extra,
    }


def stats() -> dict:
    try:
        conn = connect()
    except sqlite3.Error:
        return {"docs": 0, "chars": 0, "exists": False, "last_index_at": ""}

    try:
        row = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(chars), 0) FROM corpus_doc"
        ).fetchone()
        docs, chars = int(row[0]), int(row[1])
        meta = conn.execute(
            "SELECT value FROM corpus_meta WHERE key = 'last_index_at'"
        ).fetchone()
        last_index_at = meta[0] if meta else ""
    except sqlite3.Error:
        docs, chars, last_index_at = 0, 0, ""
    finally:
        conn.close()

    return {
        "docs": docs,
        "chars": chars,
        "exists": docs > 0,
        "last_index_at": last_index_at,
    }
