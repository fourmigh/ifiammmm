"""CBDB（中国历代人物传记资料库）客户端。

接口约定（实测 2026-12）：
- GET /cbdbapi/person?name=X      → HTML，候选列表（同名者可能很多）
- GET /cbdbapi/person?id=X&mode=json → 完整人物档案
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse

from src import net
from src.config import (
    CBDB_BASE,
    CBDB_INTERVAL,
    CBDB_MAX_CANDIDATES,
    CBDB_TIMEOUT,
    USER_AGENT,
)
from src.db import Store
from src.entity import Entity


class CbdbError(RuntimeError):
    pass


_RE_CANDIDATE = re.compile(
    r'data-person-id="(\d+)"[^>]*>.*?'
    r'<span class="cbdb-database-text">([^<]+)</span>',
    re.S,
)


def _fetch(url: str) -> str:
    try:
        return net.fetch(
            url,
            headers={
                "Accept": "*/*",
                "Accept-Language": "zh-CN,zh-TW;q=0.8,en;q=0.5",
            },
            timeout=CBDB_TIMEOUT,
            label="CBDB",
        )
    except net.Skipped as e:
        raise CbdbError("CBDB 已被跳过") from e


def search(name: str, store: Store | None = None) -> list[tuple[str, int]]:
    """按姓名检索，返回 [(姓名, person_id)]。结果会缓存。"""
    name = name.strip()
    if not name:
        return []

    if store is not None:
        cached_ids = store.get_ids(name)
        if cached_ids is not None:
            return _resolve_cached_ids(cached_ids, store)

    url = f"{CBDB_BASE}?{urllib.parse.urlencode({'name': name})}"
    html = _fetch(url)
    matches = _RE_CANDIDATE.findall(html)

    if not matches:
        # 极端情况：单条命中时页面可能直接渲染详情页，从标题里取 ID
        title_id = re.search(r"<title>[^<]*?-\s*(\d+)</title>", html)
        if title_id:
            matches = [(title_id.group(1), name)]

    result: list[tuple[str, int]] = []
    seen: set[int] = set()
    for pid_s, cand_name in matches:
        pid = int(pid_s)
        if pid in seen:
            continue
        seen.add(pid)
        result.append((cand_name.strip(), pid))
        if len(result) >= CBDB_MAX_CANDIDATES:
            break

    if store is not None:
        store.put_ids(name, [pid for _, pid in result])

    return result


def _resolve_cached_ids(ids: list[int], store: Store) -> list[tuple[str, int]]:
    """缓存里只有 ID 时，用已缓存的人物详情补出姓名；未缓存的留空待补。"""
    out: list[tuple[str, int]] = []
    missing: list[int] = []
    for pid in ids:
        payload = store.get_person(pid)
        if payload:
            ent = Entity.from_cbdb(payload)
            out.append((ent.name, pid))
        else:
            missing.append(pid)
            out.append(("", pid))
    if missing:
        # 少量补拉，避免缓存只剩 ID 时名字为空
        for pid in missing[:5]:
            try:
                ent = load_entity(pid, store)
            except CbdbError:
                continue
            out = [(ent.name if p == pid else n, p) for n, p in out]
    return out


def fetch_detail(pid: int) -> dict:
    url = f"{CBDB_BASE}?{urllib.parse.urlencode({'id': pid, 'mode': 'json'})}"
    raw = _fetch(url)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise CbdbError(f"CBDB 返回了非 JSON 内容（id={pid}）") from e


def load_entity(pid: int, store: Store, *, polite: bool = True) -> Entity:
    """取人物详情并转成 Entity；命中缓存则不请求网络。"""
    payload = store.get_person(pid)
    if payload is None:
        if polite:
            time.sleep(CBDB_INTERVAL)
        payload = fetch_detail(pid)
        store.put_person(pid, payload)
    return Entity.from_cbdb(payload)


def source_url(pid: int) -> str:
    return f"{CBDB_BASE}?id={pid}"
