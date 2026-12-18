"""角色卡：从正史本传生成性格倾向与说话目的，供 persona 拼入提示词。

只有 traits / goal / evidence 由模型写；身份、时间范围、语体、知识边界仍由
persona.build_persona 拼装。character.json 不存在或解析失败时退回通用默认。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from chat.llm.base import Message
from chat.persona import find_person, normalize

CHARACTER_FILE = "character.json"
MAX_SOURCE_CHARS = 16000
MAX_TRAITS = 3
MIN_FRAGMENT = 4

WRITER_SYSTEM = """你在为历史人物对话系统写角色卡。
只根据提供的正史本传材料，不要用小说、影视、民间印象或你自己的知识补全。

只输出 JSON，不要代码块，不要多余文字：
{"traits": ["行为倾向，2 到 3 条，每条不超过 12 字"], "goal": "面对提问者时的目的，一句话，不超过 30 字", "evidence": {"行为倾向": "本传原文短句，逐字摘录，不超过 40 字"}}

要求：
- traits 写他待人处事的样子，写长处也写缺点，不写才能和政绩：
  好：「先试其意，再定去留」「被叛则怒，然惜其才」「对看得起的人肯低头」
  不好：「用兵善设伏出奇」「唯才是举」「法令严明」
- traits 每条只写短标签，依据放进 evidence
- 用倾向词（多、常、往往、先……再……）；不用「必」「皆」「从不」「一律」这类绝对词
- 不要求凑满 3 条；材料只够支持 2 条就写 2 条
- goal 写他面对提问者时想干什么，不是概括人品：
  好：「先看对方想问什么，再决定说几分」
  不好：「以务实、重才、讲法度的态度回应提问者」
- evidence 必须是正史本传里的原文短句，逐字摘录：不改写、不缩写、不用省略号、不拼接多处
- evidence 必须直接支持这条 trait，不能用他设计别人的事来证明他自己如何
  （如不要用「使马超等疑之」证明曹操多疑）
- 只写材料里能看出来的；看不出来就留空数组或空字符串
- 不写具体事件或生平（事件由对话检索提供）
- 不写没有依据的性格（如「爱笑」「豪爽」）
- 每条 traits 都要能在材料里找到依据
- 拿不准的不写"""

# 校验引文时忽略标点空白，避免因全半角或断句差异误判
_PUNCT = re.compile(
    r"[\s\u3000「」『』【】“”‘’\"'，。！？、；：（）()《》〈〉…—·．,.!?]"
)
_EVIDENCE_SPLIT = re.compile(r"[；;\n]+")


@dataclass
class EvidenceCheck:
    """一条 trait 的引文核对结果。"""

    trait: str
    quote: str = ""
    status: str = "none"  # ok / partial / fail / none
    missing: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return {
            "ok": "原文",
            "partial": "部分未匹配",
            "fail": "未匹配",
            "none": "无依据",
        }.get(self.status, "无依据")


def _plain(text: str) -> str:
    return _PUNCT.sub("", normalize(text or ""))


def character_path(entity: dict) -> Path | None:
    folder = find_person((entity or {}).get("name", ""))
    if folder is None:
        return None
    return folder / CHARACTER_FILE


def read_source(entity: dict, *, max_chars: int | None = MAX_SOURCE_CHARS) -> str:
    """取正史本传全文；过长时保留开头与结尾（结尾通常有评曰）。

    max_chars=None 返回不截断的全文，供引文校验使用。
    """
    folder = find_person((entity or {}).get("name", ""))
    if folder is None:
        return ""
    base = folder / "01_正史" / "本传"
    if not base.exists():
        return ""

    parts: list[str] = []
    for path in sorted(base.glob("*.txt")):
        try:
            text = path.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            continue
        if text:
            parts.append(text)
    text = "\n\n".join(parts)
    if max_chars is not None and len(text) > max_chars:
        head = max_chars // 2
        tail = max_chars - head
        text = text[:head] + "\n\n……（中间略）……\n\n" + text[-tail:]
    return text


def _clean(data) -> dict:
    if not isinstance(data, dict):
        return {}

    traits: list[str] = []
    raw_traits = data.get("traits")
    if isinstance(raw_traits, list):
        for item in raw_traits:
            if not isinstance(item, str):
                continue
            value = normalize(item.strip())
            if value and value not in traits:
                traits.append(value)

    raw_goal = data.get("goal")
    goal = normalize(raw_goal.strip()) if isinstance(raw_goal, str) else ""

    raw_evidence = data.get("evidence")
    evidence: dict[str, str] = {}
    if isinstance(raw_evidence, dict):
        for key, value in raw_evidence.items():
            k = normalize(str(key).strip())
            v = normalize(str(value).strip())
            if k and v:
                evidence[k] = v

    return {
        "traits": traits[:MAX_TRAITS],
        "goal": goal,
        "evidence": evidence,
    }


def parse_character(text: str) -> dict:
    if not text:
        return {}
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return {}
    return _clean(data)


def verify_character(entity: dict, character: dict) -> dict[str, EvidenceCheck]:
    """核对每条 trait 的 evidence 是否能在完整本传中找到原文片段。

    evidence 按分号拆成片段，每段至少 MIN_FRAGMENT 字；去标点、统一简体后
    全部能在本传全文中找到才算 ok。
    """
    card = _clean(character or {})
    traits = card.get("traits") or []
    evidence = card.get("evidence") or {}
    source = _plain(read_source(entity, max_chars=None))

    checks: dict[str, EvidenceCheck] = {}
    for trait in traits:
        quote = str(evidence.get(trait) or "").strip()
        check = EvidenceCheck(trait=trait, quote=quote)
        if not quote:
            checks[trait] = check
            continue

        fragments = [part.strip() for part in _EVIDENCE_SPLIT.split(quote) if part.strip()]
        matched = 0
        missing: list[str] = []
        for fragment in fragments:
            plain = _plain(fragment)
            if len(plain) >= MIN_FRAGMENT and plain in source:
                matched += 1
            else:
                missing.append(fragment)

        check.missing = missing
        if fragments and matched == len(fragments):
            check.status = "ok"
        elif matched > 0:
            check.status = "partial"
        else:
            check.status = "fail"
        checks[trait] = check
    return checks


def generate_character(
    entity: dict,
    provider,
    *,
    temperature: float = 0.3,
    max_source_chars: int = MAX_SOURCE_CHARS,
    feedback: str = "",
    previous: dict | None = None,
) -> dict:
    """调模型写一份角色卡；无本传或输出无法解析时返回空 dict。

    带 feedback 重试时，若给了 previous，就把上一版角色卡一并给模型，
    只修改有问题的条目，其余原样保留；没给 previous 则整张重写。
    """
    name = (entity or {}).get("name", "")
    source = read_source(entity, max_chars=max_source_chars)
    if not source:
        return {}

    user = f"【人物】{name}\n\n【正史本传】\n{source}"
    has_previous = bool(
        previous and (previous.get("traits") or previous.get("goal"))
    )
    if feedback.strip() and has_previous:
        user += (
            "\n\n【上一版角色卡】\n"
            + json.dumps(_clean(previous), ensure_ascii=False, indent=2)
            + "\n\n【上一版的问题】\n"
            + feedback.strip()
            + "\n\n请只修改被点名的条目；其余 traits、goal、evidence 原样保留，"
            "不要改动措辞。仍输出完整的角色卡 JSON，不要解释。"
        )
    elif feedback.strip():
        user += (
            "\n\n【上一版的问题】\n"
            + feedback.strip()
            + "\n\n请针对这些问题重新写一份角色卡。仍只输出 JSON，不要解释。"
        )
    messages = [
        Message("system", WRITER_SYSTEM),
        Message("user", user),
    ]
    try:
        response = provider.chat(messages, temperature=temperature, max_tokens=600)
    except Exception:
        return {}
    return parse_character(response.text)


def load_character(entity: dict) -> dict:
    path = character_path(entity)
    if path is None or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return _clean(data)


def save_character(entity: dict, character: dict) -> Path | None:
    path = character_path(entity)
    if path is None:
        return None
    path.write_text(
        json.dumps(_clean(character), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path
