"""角色卡独立评审：检查依据、具体度、辨识度、棱角、副作用与 goal。

评审员不扮演人物、不写对话，只判断。沿用当前 provider，使用独立 prompt 与独立调用。
输出分硬问题（blocking，影响通过）和提示（notes，不影响通过）。
解析失败或调用异常时 available=False，不阻止保存。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from chat.character import EvidenceCheck, read_source, verify_character
from chat.llm.base import Message

MAX_BLOCKING = 2
MAX_NOTES = 3

REVIEWER_SYSTEM = """你是角色卡评审。只做检查，不扮演人物，不写对话，不解释。

角色卡会拼进历史人物的系统提示词，只影响人物态度与说话方式，不提供事实。
只根据给出的正史本传、角色卡和程序核对结果判断；不要用小说、影视、民间印象或
你记忆中的历史知识补全。

只报两类意见。

【硬问题 blocking】只有以下情况才算：
1. 引文不支持：evidence 与 trait 无关、错配（如拿设计别人的事证明自己），
   或程序标注引文未在本传原文中找到。
2. 不是行为倾向：空泛形容词、才能、政绩、具体事件或生平经历。
3. 绝对词被直接反例否定：标签用「必」「皆」「从不」「一律」等词，且本传在同一类
   情境中有反例。
4. goal 不是面对提问者的对话策略（如只是人品总结或口号）。
5. 条目直接矛盾：两条对同一情境给出相反要求。
6. 缺少 traits、goal，或全部条目都不是行为倾向。

【提示 notes】可以更好，但不影响通过：
- 辨识度一般、可以更具体、可以补另一面、evidence 可以更短等。
- 以下都不算硬问题：
  - 倾向有反例，但标签用了倾向词（多、常、往往、先……再……）
  - 一条标签只覆盖人物的一个侧面
  - 不足 3 条
  - 全是正面或全是负面
  - 同时写记仇和惜才，不同情境有不同面向

硬问题最多 2 条，同一条 trait 只报最严重的一条；提示最多 3 条。
每条 trait 必须逐字取自角色卡里已有的 trait，或者填 "goal"；不要对不存在的 trait 提意见。
不要写替代标签，也不要写替代引文；direction 只说明往哪个方向改
（如「收窄到引文能支持的范围」「删去绝对词」「换一条直接支持的引文」）。
没有把握的问题不要报。

评分（0 到 100 的整数），只用于同一批候选之间排序：
- 90-100：无硬问题，引文都可查且直接支持，标签具体有辨识度，goal 可执行
- 75-89：无硬问题，但有提示或个别标签偏弱
- 60-74：有 1 条硬问题
- 60 以下：有 2 条及以上硬问题，或引文大量未匹配、整体不可用

只输出 JSON，不要代码块，不要多余文字：
{"score": 86, "blocking": [], "notes": [{"trait": "goal", "note": "可以再具体些"}], "advice": "可用。"}
{"score": 65, "blocking": [{"trait": "亲仇必复，所过残戮", "problem": "引文只证明复仇动机，不涉及残戮", "direction": "收窄到引文能支持的范围，或补对应引文"}], "notes": [], "advice": "第三条需改。"}"""


@dataclass
class CharacterIssue:
    trait: str = ""
    problem: str = ""
    direction: str = ""

    def text(self) -> str:
        name = "goal（你要什么）" if self.trait == "goal" else self.trait
        parts: list[str] = []
        if self.problem.strip():
            parts.append(self.problem.strip().rstrip("。"))
        if self.direction.strip():
            parts.append("方向：" + self.direction.strip().rstrip("。"))
        body = "；".join(parts) or "有问题"
        return f"「{name}」：{body}" if name else body


@dataclass
class CharacterNote:
    trait: str = ""
    note: str = ""

    def text(self) -> str:
        name = "goal（你要什么）" if self.trait == "goal" else self.trait
        text = self.note.strip()
        return f"「{name}」：{text}" if name else text


@dataclass
class CharacterReview:
    available: bool = False
    score: int | None = None
    blocking: list[CharacterIssue] = field(default_factory=list)
    notes: list[CharacterNote] = field(default_factory=list)
    advice: str = ""
    raw: str = ""

    @property
    def ok(self) -> bool:
        return self.available and not self.blocking


def _score(value) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    return max(0, min(100, number))


def _resolve_trait(raw, traits: list[str]) -> str:
    value = str(raw or "").strip().strip("「」『』“”\"' ")
    if value.lower() == "goal" or value in ("goal（你要什么）", "你要什么"):
        return "goal"
    if value in traits:
        return value
    for trait in traits:
        if trait.strip() == value:
            return trait
    return ""


def _build_prompt(
    entity: dict,
    character: dict,
    checks: dict[str, EvidenceCheck],
    source: str,
) -> str:
    name = (entity or {}).get("name", "")
    card = {
        "traits": list(character.get("traits") or []),
        "goal": character.get("goal") or "",
        "evidence": dict(character.get("evidence") or {}),
    }
    lines = [
        f"【人物】{name}",
        "",
        "【正史本传】",
        source or "（无）",
        "",
        "【待评角色卡】",
        json.dumps(card, ensure_ascii=False, indent=2),
        "",
        "【程序核对】",
    ]
    if checks:
        for trait, check in checks.items():
            if check.status == "ok":
                lines.append(f"- 「{trait}」：引文在本传原文中可查")
            elif check.status == "none":
                lines.append(f"- 「{trait}」：没有提供 evidence")
            elif check.status == "partial":
                missing = "；".join(check.missing) or check.quote
                lines.append(
                    f"- 「{trait}」：部分引文未在本传原文中找到，未匹配片段：{missing}"
                )
            else:
                missing = "；".join(check.missing) or check.quote
                lines.append(
                    f"- 「{trait}」：引文未在本传原文中找到，未匹配片段：{missing}"
                )
    else:
        lines.append("- （无）")
    return "\n".join(lines)


def parse_review(text: str, character: dict) -> CharacterReview:
    if not text:
        return CharacterReview(available=False)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return CharacterReview(available=False, raw=text)
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return CharacterReview(available=False, raw=text)
    if not isinstance(data, dict):
        return CharacterReview(available=False, raw=text)

    traits = [
        str(trait).strip()
        for trait in (character or {}).get("traits") or []
        if str(trait).strip()
    ]

    blocking: list[CharacterIssue] = []
    seen_blocking: set[str] = set()
    raw_blocking = data.get("blocking")
    if isinstance(raw_blocking, list):
        for raw in raw_blocking:
            if len(blocking) >= MAX_BLOCKING:
                break
            if not isinstance(raw, dict):
                continue
            trait = _resolve_trait(raw.get("trait"), traits)
            if not trait or trait in seen_blocking:
                continue
            problem = str(raw.get("problem") or raw.get("detail") or "").strip()
            direction = str(
                raw.get("direction") or raw.get("suggestion") or ""
            ).strip()
            if not problem and not direction:
                continue
            seen_blocking.add(trait)
            blocking.append(
                CharacterIssue(
                    trait=trait,
                    problem=problem,
                    direction=direction,
                )
            )

    notes: list[CharacterNote] = []
    seen_notes: set[str] = set()
    raw_notes = data.get("notes")
    if isinstance(raw_notes, list):
        for raw in raw_notes:
            if len(notes) >= MAX_NOTES:
                break
            if not isinstance(raw, dict):
                continue
            trait = _resolve_trait(raw.get("trait"), traits)
            if not trait or trait in seen_blocking or trait in seen_notes:
                continue
            note = str(raw.get("note") or raw.get("detail") or "").strip()
            if not note:
                continue
            seen_notes.add(trait)
            notes.append(CharacterNote(trait=trait, note=note))

    return CharacterReview(
        available=True,
        score=_score(data.get("score")),
        blocking=blocking,
        notes=notes,
        advice=str(data.get("advice") or "").strip(),
        raw=text,
    )


def review_character(
    entity: dict,
    character: dict,
    provider,
    checks: dict[str, EvidenceCheck] | None = None,
    *,
    temperature: float = 0.0,
) -> CharacterReview:
    """独立评审一张角色卡；调用或解析失败返回 available=False。"""
    if not character or not (character.get("traits") or character.get("goal")):
        return CharacterReview(available=False)
    if checks is None:
        checks = verify_character(entity, character)

    prompt = _build_prompt(entity, character, checks, read_source(entity))
    messages = [
        Message("system", REVIEWER_SYSTEM),
        Message("user", prompt),
    ]
    try:
        response = provider.chat(messages, temperature=temperature, max_tokens=600)
    except Exception:
        return CharacterReview(available=False)
    return parse_review(response.text, character)


def feedback_text(
    checks: dict[str, EvidenceCheck] | None,
    review: CharacterReview | None,
) -> str:
    """把引文未匹配和硬问题汇总成修改提示；没有问题返回空字符串。

    提示（notes）和总评不进入反馈，避免把软建议当硬要求反复改。
    """
    parts: list[str] = []
    for trait, check in (checks or {}).items():
        if check.status == "ok":
            continue
        if check.status == "none":
            parts.append(
                f"- 「{trait}」没有写 evidence，"
                "必须从本传原文摘一句直接支持它的短句"
            )
        else:
            missing = "；".join(check.missing) or check.quote
            parts.append(
                f"- 「{trait}」的 evidence 在本传原文中找不到：{missing}，"
                "请改成逐字原文"
            )

    if review is not None and review.available:
        for issue in review.blocking:
            parts.append("- " + issue.text())
    return "\n".join(parts)
