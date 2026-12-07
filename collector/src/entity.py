"""人物实体模型：把 CBDB 的 XML 式 JSON 收敛成统一结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Entity:
    person_id: int
    name: str
    english_name: str = ""
    dynasty: str = ""
    dynasty_birth: str = ""
    birth: str = ""
    death: str = ""
    index_year: str = ""
    years_lived: str = ""
    address: str = ""
    # (类型, 名称)，如 ("字", "子瞻")
    aliases: list[tuple[str, str]] = field(default_factory=list)
    postings: list[str] = field(default_factory=list)
    statuses: list[str] = field(default_factory=list)
    entries: list[str] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)
    notes: str = ""
    sources: list[str] = field(default_factory=list)

    # ---------- 派生 ----------
    @property
    def alias_names(self) -> list[str]:
        return [n for _, n in self.aliases if n]

    def birth_death(self) -> str:
        birth = _clean_year(self.birth)
        death = _clean_year(self.death)
        if birth and death:
            return f"{birth}–{death}"
        if birth:
            return f"{birth}–?"
        if death:
            return f"?–{death}"
        year = self.year_number()
        if year != 99999:
            return f"约{year}"
        return "生卒未详"

    def effective_dynasty(self) -> str:
        """朝代：先用 CBDB 字段，缺失时按生卒年推断。"""
        for raw in (self.dynasty_birth, self.dynasty):
            if raw and raw not in ("未詳", "不详", "0"):
                return raw
        year = self.year_number()
        if year != 99999:
            return _infer_dynasty(year)
        return "—"

    def sort_score(self) -> int:
        """信息完整度：越重要的人物分越高，用于候选排序。"""
        score = 0
        if self.birth or self.death:
            score += 100
        if self.postings:
            score += 40
        if self.statuses:
            score += 30
        if self.entries:
            score += 20
        if self.texts:
            score += 25
        if self.alias_names:
            score += 15
        return score

    def year_number(self) -> int:
        for raw in (self.index_year, self.birth, self.death):
            raw = _clean_year(raw)
            if raw:
                try:
                    return int(raw)
                except ValueError:
                    continue
        return 99999

    def alias_line(self) -> str:
        """按类型分组，如「字子瞻 · 号东坡居士 · 谥文忠」。"""
        grouped: dict[str, list[str]] = {}
        for typ, val in self.aliases:
            if not val:
                continue
            tag = "" if typ in ("", "未詳", "别名、曾用名") else typ
            grouped.setdefault(tag, []).append(val)
        parts = []
        for tag, vals in grouped.items():
            joined = "、".join(vals)
            parts.append(f"{tag}{joined}" if tag else joined)
        return " · ".join(parts) if parts else "（无）"

    def short_label(self) -> str:
        """候选卡片用的一行身份描述：身份 > 官职 > 科第 > 著作。"""
        statuses = [s for s in self.statuses if not s.startswith("[")]
        if statuses:
            return "·".join(statuses[:2])
        if self.postings:
            return self.postings[0]
        if self.entries:
            return self.entries[0]
        if self.texts:
            return "著《" + self.texts[0] + "》"
        return "—"

    def to_dict(self) -> dict[str, Any]:
        return {
            "person_id": self.person_id,
            "name": self.name,
            "english_name": self.english_name,
            "dynasty": self.dynasty,
            "dynasty_birth": self.dynasty_birth,
            "birth": self.birth,
            "death": self.death,
            "index_year": self.index_year,
            "years_lived": self.years_lived,
            "address": self.address,
            "aliases": self.aliases,
            "postings": self.postings,
            "statuses": self.statuses,
            "entries": self.entries,
            "texts": self.texts,
            "notes": self.notes,
            "sources": self.sources,
        }

    # ---------- 解析 ----------
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Entity":
        """从本地 entity.json 重建实体（用于合并已保存的补充信息）。"""
        aliases: list[tuple[str, str]] = []
        for item in data.get("aliases") or []:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                aliases.append((_s(item[0]), _s(item[1])))

        def _strings(key: str) -> list[str]:
            value = data.get(key) or []
            if not isinstance(value, list):
                return []
            return [_s(item) for item in value if _s(item)]

        return cls(
            person_id=_to_int(data.get("person_id")),
            name=_s(data.get("name")) or "（无名）",
            english_name=_s(data.get("english_name")),
            dynasty=_s(data.get("dynasty")),
            dynasty_birth=_s(data.get("dynasty_birth")),
            birth=_s(data.get("birth")),
            death=_s(data.get("death")),
            index_year=_s(data.get("index_year")),
            years_lived=_s(data.get("years_lived")),
            address=_s(data.get("address")),
            aliases=aliases,
            postings=_strings("postings"),
            statuses=_strings("statuses"),
            entries=_strings("entries"),
            texts=_strings("texts"),
            notes=_s(data.get("notes")),
            sources=_strings("sources"),
        )

    @classmethod
    def from_cbdb(cls, payload: dict[str, Any]) -> "Entity":
        person = _get(payload, "Package", "PersonAuthority", "PersonInfo", "Person")
        basic = _obj(_get(person, "BasicInfo"))

        aliases = []
        for item in _as_list(_get(person, "PersonAliases", "Alias")):
            aliases.append((_s(item.get("AliasType")), _s(item.get("AliasName"))))

        postings = []
        for item in _as_list(_get(person, "PersonPostings", "Posting")):
            office = _s(item.get("OfficeName"))
            addr = _s(item.get("AddrName"))
            year = _s(item.get("FirstYear"))
            if not office:
                continue
            label = office
            if addr and addr not in ("[未詳]", "未詳", "0"):
                label += f"（{addr}）"
            if year and year != "0":
                label += f" {year}"
            if label not in postings:
                postings.append(label)

        statuses = [
            _s(x.get("StatusName"))
            for x in _as_list(_get(person, "PersonSocialStatus", "SocialStatus"))
            if _s(x.get("StatusName"))
        ]

        entries = []
        for item in _as_list(_get(person, "PersonEntryInfo", "Entry")):
            code = _s(item.get("EntryCode"))
            year = _clean_year(_s(item.get("RuShiYear")))
            if code:
                entries.append(f"{code} {year}".strip() if year else code)

        texts = []
        for item in _as_list(_get(person, "PersonTexts", "Text")):
            name = _s(item.get("TextName"))
            role = _s(item.get("Role"))
            if not name:
                continue
            label = name if role in ("", "未詳") else f"{name}（{role}）"
            if label not in texts:
                texts.append(label)

        sources = [
            _s(x.get("Source"))
            for x in _as_list(_get(person, "PersonSources", "Source"))
            if _s(x.get("Source"))
        ]

        return cls(
            person_id=_to_int(basic.get("PersonId")),
            name=_s(basic.get("ChName")) or "（无名）",
            english_name=_s(basic.get("EngName")),
            dynasty=_s(basic.get("Dynasty")),
            dynasty_birth=_s(basic.get("DynastyBirth")),
            birth=_s(basic.get("YearBirth")),
            death=_s(basic.get("YearDeath")),
            index_year=_s(basic.get("IndexYear")),
            years_lived=_s(basic.get("YearsLived")),
            address=_s(basic.get("IndexAddr")),
            aliases=aliases,
            postings=postings,
            statuses=statuses,
            entries=entries,
            texts=texts,
            notes=_s(basic.get("Notes")),
            sources=sources,
        )


def _get(obj: Any, *keys: str, default: Any = None) -> Any:
    """逐层取值；中途遇到非 dict（CBDB 空字段常为 ""）立即返回 default。"""
    cur = obj
    for key in keys:
        if isinstance(cur, dict):
            cur = cur.get(key, default)
        else:
            return default
    return cur


def _obj(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[dict]:
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, dict)]
    return []


def _s(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _to_int(value: Any) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


def _clean_year(value: str) -> str:
    """CBDB 用 0 表示未知年份。"""
    value = (value or "").strip()
    return "" if value in ("0", "未詳") else value


_DYNASTY_BOUNDS: list[tuple[int, str]] = [
    (-206, "秦"),
    (220, "漢"),
    (265, "三國"),
    (420, "晉"),
    (589, "南北朝"),
    (618, "隋"),
    (907, "唐"),
    (960, "五代"),
    (1127, "北宋"),
    (1279, "南宋"),
    (1368, "元"),
    (1644, "明"),
    (1912, "清"),
]


def _infer_dynasty(year: int) -> str:
    if year < -221:
        return "先秦"
    for limit, name in _DYNASTY_BOUNDS:
        if year < limit:
            return name
    return "近代"
