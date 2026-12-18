"""角色卡独立评审：检查依据、具体度、辨识度、棱角、副作用与 goal。

评审员不扮演人物、不写对话，只判断。沿用当前 provider，使用独立 prompt 与独立调用。
解析失败或调用异常时 available=False，不阻止保存。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from chat.character import EvidenceCheck, read_source, verify_character
from chat.llm.base import Message

MAX_ISSUES = 3

REVIEWER_SYSTEM = """你是角色卡评审。只做检查，不扮演人物，不写对话，不解释。

角色卡会被拼进历史人物的系统提示词，只影响人物的态度和说话方式，不提供事实。
根据给出的正史本传和角色卡，检查：

1. 依据：每条 trait 的 evidence 是否能在正史本传中找到，并且真的支持这条 trait。
   引文讲的是别的事，或只能证明无关的内容，就不算依据。
2. 具体：trait 是不是待人处事的行为倾向。空泛形容词、才能、政绩、具体事件都不合格。
3. 辨识度：放到别的历史人物身上是否也成立。人人通用的标签不合格。
4. 棱角：是否全是正面评价；只有优点、没有缺点或张力的，要指出来。
5. 副作用：这条 trait 会不会让对话中的模型过度设防、轻易示弱、动辄盘问对方，
   或和人物已知的经历冲突。
6. goal：是否说明面对提问者时怎么答（策略或态度），而不是人品总结；是否简短可执行。

只根据给出的本传和角色卡判断，不要用小说、影视、民间印象或你记忆中的历史知识补全。
没有把握的问题不要报。

每条 issue 的 trait 必须逐字取自角色卡里已有的 trait，或者填 "goal"。
不要对不存在的 trait 提意见。

只输出 JSON，不要代码块，不要多余文字：
{"score": 72, "verdict": "revise", "issues": [{"trait": "对看得起的人肯低头", "problem": "引文讲的是政治退让，支持不了这条标签", "suggestion": "改为有原文依据的「能容人，不念旧恶」"}], "advice": "第三条换掉，其余可用。"}
{"score": 88, "verdict": "pass", "issues": [], "advice": "三条都有直接依据，可用。"}

要求：
- score 取 0 到 100 的整数；verdict 只取 pass 或 revise
- 发现问题时 verdict 用 revise
- problem 和 suggestion 要短、具体，能直接照做
- 没有问题就返回空的 issues，不要凑数"""


@dataclass
class CharacterIssue:
    trait: str = ""
    problem: str = ""
    suggestion: str = ""

    def text(self) -> str:
        name = "goal（你要什么）" if self.trait == "goal" else self.trait
        parts: list[str] = []
        if self.problem.strip():
            parts.append(self.problem.strip().rstrip("。"))
        if self.suggestion.strip():
            parts.append("建议：" + self.suggestion.strip().rstrip("。"))
        body = "；".join(parts) or "有问题"
        return f"「{name}」：{body}" if name else body


@dataclass
class CharacterReview:
    available: bool = False
    score: int | None = None
    verdict: str = ""  # pass / revise
    issues: list[CharacterIssue] = field(default_factory=list)
    advice: str = ""
    raw: str = ""

    @property
    def ok(self) -> bool:
        return self.available and self.verdict != "revise" and not self.issues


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
    issues: list[CharacterIssue] = []
    raw_issues = data.get("issues")
    if isinstance(raw_issues, list):
        for raw in raw_issues:
            if not isinstance(raw, dict):
                continue
            trait = _resolve_trait(raw.get("trait"), traits)
            if not trait:
                continue
            problem = str(raw.get("problem") or raw.get("detail") or "").strip()
            suggestion = str(raw.get("suggestion") or "").strip()
            if not problem and not suggestion:
                continue
            issues.append(
                CharacterIssue(
                    trait=trait,
                    problem=problem,
                    suggestion=suggestion,
                )
            )
    issues = issues[:MAX_ISSUES]

    verdict = str(data.get("verdict") or "").strip().lower()
    if verdict not in ("pass", "revise"):
        verdict = "revise" if issues else "pass"
    if issues and verdict == "pass":
        verdict = "revise"

    return CharacterReview(
        available=True,
        score=_score(data.get("score")),
        verdict=verdict,
        issues=issues,
        advice=str(data.get("advice") or "").strip(),
        raw=text,
    )


def review_character(
    entity: dict,
    character: dict,
    provider,
    checks: dict[str, EvidenceCheck] | None = None,
    *,
    temperature: float = 0.2,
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
    """把引文核对和评审意见汇总成重试提示；没有问题返回空字符串。"""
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

    if review is not None and review.available and not review.ok:
        for issue in review.issues:
            parts.append("- " + issue.text())
        if review.advice:
            parts.append("- 总评：" + review.advice)
    return "\n".join(parts)
