"""角色卡：从正史本传生成性格倾向与说话目的，供 persona 拼入提示词。

只有 traits / goal / evidence 由模型写；身份、时间范围、语体、知识边界仍由
persona.build_persona 拼装。character.json 不存在或解析失败时退回通用默认。
"""

from __future__ import annotations

import json
from pathlib import Path

from chat.llm.base import Message
from chat.persona import find_person, normalize

CHARACTER_FILE = "character.json"
MAX_SOURCE_CHARS = 16000
MAX_TRAITS = 3

WRITER_SYSTEM = """你在为历史人物对话系统写角色卡。
只根据提供的正史本传材料，不要用小说、影视、民间印象或你自己的知识补全。

只输出 JSON，不要代码块，不要多余文字：
{"traits": ["行为倾向，最多 3 条，每条不超过 12 字"], "goal": "面对提问者时的目的，一句话，不超过 30 字", "evidence": {"行为倾向": "材料里的简短依据"}}

要求：
- traits 写他待人处事的样子（包括疑心、记仇这类缺点），不写才能和政绩：
  好：「多疑，先试探再表态」「对看得起的人肯低头」「记仇，反了必报」
  不好：「用兵善设伏出奇」「唯才是举」「法令严明」
- traits 每条只写短标签，依据放进 evidence
- goal 写他面对提问者时想干什么，不是概括人品：
  好：「先看对方想问什么，再决定说几分」
  不好：「以务实、重才、讲法度的态度回应提问者」
- 只写材料里能看出来的；看不出来就留空数组或空字符串
- 不写具体事件或生平（事件由对话检索提供）
- 不写没有依据的性格（如「爱笑」「豪爽」）
- 每条 traits 都要能在材料里找到依据
- 拿不准的不写"""


def character_path(entity: dict) -> Path | None:
    folder = find_person((entity or {}).get("name", ""))
    if folder is None:
        return None
    return folder / CHARACTER_FILE


def read_source(entity: dict, *, max_chars: int = MAX_SOURCE_CHARS) -> str:
    """取正史本传全文；过长时保留开头与结尾（结尾通常有评曰）。"""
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
    if len(text) > max_chars:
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


def generate_character(
    entity: dict,
    provider,
    *,
    temperature: float = 0.3,
    max_source_chars: int = MAX_SOURCE_CHARS,
) -> dict:
    """调模型写一份角色卡；无本传或输出无法解析时返回空 dict。"""
    name = (entity or {}).get("name", "")
    source = read_source(entity, max_chars=max_source_chars)
    if not source:
        return {}

    messages = [
        Message("system", WRITER_SYSTEM),
        Message("user", f"【人物】{name}\n\n【正史本传】\n{source}"),
    ]
    try:
        response = provider.chat(messages, temperature=temperature, max_tokens=400)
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
