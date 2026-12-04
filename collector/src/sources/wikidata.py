"""Wikidata 人物补全。

用途：CBDB 的部分人物记录缺少「字」，导致正史定位只能裸名搜索。
Wikidata 的 P1782 就是「字」（courtesy name）。

匹配策略：
    wbsearchentities 取候选 → 批量取 claims → 用生卒年（P569/P570）
    与 CBDB 的 birth/death 比对（±3 年）确认是同一个人。
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse

from src import net

API = "https://www.wikidata.org/w/api.php"
LABEL = "Wikidata"

COURTESY_PROP = "P1782"  # 字
BIRTH_PROP = "P569"
DEATH_PROP = "P570"

MIN_INTERVAL = 1.0
_last_request = 0.0


class WikidataError(RuntimeError):
    pass


def _throttle() -> None:
    global _last_request
    now = time.time()
    wait = MIN_INTERVAL - (now - _last_request)
    if wait > 0:
        time.sleep(wait)
    _last_request = time.time()


def _api(params: dict, *, retries: int = 2) -> dict:
    query = {"format": "json", **params}
    url = API + "?" + urllib.parse.urlencode(query)

    raw = ""
    for attempt in range(retries + 1):
        _throttle()
        try:
            raw = net.fetch(url, label=LABEL, timeout=20)
            break
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < retries:
                time.sleep(8 * (attempt + 1))
                continue
            raise WikidataError("Wikidata 限流（HTTP 429），请稍后再试") from e

    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise WikidataError("Wikidata 返回了非 JSON 内容") from e


def search(name: str, limit: int = 8) -> list[dict]:
    data = _api(
        {
            "action": "wbsearchentities",
            "search": name,
            "language": "zh",
            "uselang": "zh",
            "limit": str(limit),
        }
    )
    return data.get("search", [])


def get_entities(ids: list[str]) -> dict:
    if not ids:
        return {}
    data = _api(
        {
            "action": "wbgetentities",
            "ids": "|".join(ids),
            "props": "labels|aliases|claims",
            "languages": "zh|zh-hans|zh-hant|en",
        }
    )
    return data.get("entities", {})


def _parse_year(value: str) -> int | None:
    """解析 Wikidata 时间值，如 '+0155-00-00T00:00:00Z' → 155。"""
    if not value:
        return None
    sign = -1 if value.startswith("-") else 1
    body = value.lstrip("+-")
    head = body.split("-", 1)[0]
    try:
        return sign * int(head)
    except ValueError:
        return None


def _claim_years(claims: dict, prop: str) -> int | None:
    for claim in claims.get(prop, [])[:1]:
        datavalue = claim.get("mainsnak", {}).get("datavalue", {})
        value = datavalue.get("value")
        if isinstance(value, dict):
            year = _parse_year(str(value.get("time", "")))
            if year is not None:
                return year
    return None


def _to_int(text: str) -> int | None:
    text = str(text or "").strip()
    if not text or not text.lstrip("-").isdigit():
        return None
    value = int(text)
    return None if value == 0 else value


def _string_values(claims: dict, prop: str) -> list[str]:
    values: list[str] = []
    for claim in claims.get(prop, []):
        datavalue = claim.get("mainsnak", {}).get("datavalue", {})
        value = datavalue.get("value")
        if isinstance(value, str) and value.strip():
            values.append(value.strip())
    return values


def _pick_label(entity: dict) -> str:
    labels = entity.get("labels", {})
    for lang in ("zh-hans", "zh", "zh-hant", "en"):
        if lang in labels:
            return labels[lang].get("value", "")
    return ""


def _build_result(qid: str, entities: dict) -> dict:
    entity = entities.get(qid, {})
    claims = entity.get("claims", {})

    aliases: list[str] = []
    for lang in ("zh", "zh-hans", "zh-hant"):
        for item in entity.get("aliases", {}).get(lang, []):
            value = item.get("value", "").strip()
            if value and value not in aliases:
                aliases.append(value)

    return {
        "qid": qid,
        "label": _pick_label(entity),
        "courtesy_names": _string_values(claims, COURTESY_PROP),
        "aliases": aliases,
    }


def find_person(name: str, birth: str = "", death: str = "") -> dict | None:
    """按姓名 + 生卒年匹配 Wikidata 人物，返回 {qid, label, courtesy_names, aliases}。"""
    results = search(name)
    if not results:
        return None

    ids = [r["id"] for r in results[:8]]
    entities = get_entities(ids)

    want_birth = _to_int(birth)
    want_death = _to_int(death)

    # 无生卒年可用时，只接受「label 与姓名完全一致」且唯一的候选，避免误配
    if want_birth is None and want_death is None:
        exact = [qid for qid in ids if _pick_label(entities.get(qid, {})) == name]
        if len(exact) != 1:
            return None
        return _build_result(exact[0], entities)

    best_qid: str | None = None
    best_score = -1

    for qid in ids:
        entity = entities.get(qid, {})
        claims = entity.get("claims", {})
        score = 0

        got_birth = _claim_years(claims, BIRTH_PROP)
        got_death = _claim_years(claims, DEATH_PROP)

        if want_birth is not None and got_birth is not None:
            if abs(want_birth - got_birth) <= 3:
                score += 2
        if want_death is not None and got_death is not None:
            if abs(want_death - got_death) <= 3:
                score += 2

        if score > best_score:
            best_score = score
            best_qid = qid

    # 至少有一个年份匹配才算数
    if best_qid is None or best_score < 2:
        return None

    return _build_result(best_qid, entities)


def courtesy_names(name: str, birth: str = "", death: str = "") -> list[str]:
    """便捷函数：直接返回匹配到的人物的「字」。"""
    person = find_person(name, birth, death)
    return person["courtesy_names"] if person else []
