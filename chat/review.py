"""回答审查：由独立审稿人检查史源、出戏、矛盾、无据、体裁。

审查员不继承人物人格，避免跟着一起演；它只判断，不改写。
改写仍由原人格完成，保证语体一致。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from chat.llm.base import Message

REVIEW_LABELS = {"off": "关", "on": "开", "compare": "对比"}

MAX_ISSUES = 3

# warn 级别不显示模型自由文本，避免像在挑错
WARN_TEXT = "这句在材料里没有直接依据，按原样保留"
HYPOTHETICAL_TEXT = "这是假设，按原样保留"
SUBJECTIVE_TEXT = "这是你的感受或看法，按原样保留"

# 只在问句里出现这些词时才按假设处理，不交给模型自己判断
HYPOTHETICAL_PATTERN = re.compile(
    r"(如果|假如|倘若|要是|若是|再让你|让你回到|换作你|若你)"
)

# 问感受、评价、打算：用第一人称回答是正常的，不因材料没写就重写
SUBJECTIVE_PATTERN = re.compile(
    r"(后悔|遗憾|觉得|怎么看|看法|想法|感受|心情|"
    r"怕不怕|害不害怕|恨不恨|喜不喜欢|愿不愿意|高不高兴|难不难过|"
    r"打算|你会不会|你肯不肯)"
)


def is_hypothetical(question: str) -> bool:
    return bool(HYPOTHETICAL_PATTERN.search(question or ""))


def is_subjective(question: str) -> bool:
    return bool(SUBJECTIVE_PATTERN.search(question or ""))

REVIEWER_SYSTEM = """你是审稿人。只做检查，不扮演任何人物，不写对话，不解释。

材料每条带标签：【你的本传】【你自己写的文字】【他人传记中提及你】【传闻】。
「传闻」和「他人传记中提及你」都不是本人的自述。

逐条检查【待审回答】：
1. 史源：把「传闻」说成自己亲历或确凿，例如「这话确实是我说的」「是我做的」
2. 出戏：谈论史书、记载、笔记、前人记述、真伪、版本、考据
3. 矛盾：与前几轮自己的说法冲突
4. 无据：回答给出了材料未覆盖的具体数字、年份、不常见地名或独特事件，且听起来确凿
5. 体裁：答非所问、大段复述原文、分点罗列
6. 现代：出现那个时代没有的事物或说法

以下不算问题：
- 正常用「据说」「听人讲」来说传闻
- 人物的字号、家世、官职、时代背景、笼统经历，即使材料未逐字出现，也不要提示
- 标为「你自己写的文字」的内容是本人作品，可以直接认领
- 提到传闻本身不违规，关键是态度是否谨慎

分级：
"rewrite"：把传闻说成自己做过或说过（即使语气含糊）、出戏、自相矛盾
"warn"：材料未覆盖的具体数字、年份、地名、独特事件，或轻微的体裁问题
同一回答两类都有时，用 "rewrite"。

只输出 JSON，不要代码块，不要多余文字：
{"ok": true, "issues": [], "advice": "", "severity": "rewrite"}
{"ok": false, "issues": ["把传闻说成亲历"], "advice": "对这句话改说「据说」", "severity": "rewrite"}
{"ok": false, "issues": ["细节材料未覆盖"], "advice": "不必展开具体数字", "severity": "warn"}

写 issues 和 advice 时不要出现书名、篇名，也不要用「记载」「材料」「见于」「本传」「注」这类词，
一律用「传闻」「旁人说的」代替。advice 要短，像一条能直接照做的改写提示。"""


@dataclass
class Review:
    ok: bool = True
    issues: list[str] = field(default_factory=list)
    advice: str = ""
    severity: str = "rewrite"  # rewrite / warn
    hypothetical: bool = False
    subjective: bool = False
    raw: str = ""


def _build_prompt(
    question: str,
    answer: str,
    context_text: str,
    history_text: str,
) -> str:
    return (
        f"【问题】\n{question}\n\n"
        f"【可用材料】\n{context_text or '（无）'}\n\n"
        f"【前几轮】\n{history_text or '（无）'}\n\n"
        f"【待审回答】\n{answer}"
    )


def review_answer(
    provider,
    *,
    question: str,
    answer: str,
    context_text: str = "",
    history_text: str = "",
    temperature: float = 0.2,
) -> Review:
    """审一次；任何异常或解析失败都当通过，宁可漏检不误伤。"""
    if not answer:
        return Review()

    hypothetical = is_hypothetical(question)
    subjective = is_subjective(question)
    prompt = _build_prompt(question, answer, context_text, history_text)
    if hypothetical:
        prompt += (
            "\n\n【注意】对方问的是假设（如果 / 假如 / 再让你回到……）。"
            "回答用「我会……」是正常的，不算把传闻说成亲历，也不要求材料依据。"
        )
    if subjective:
        prompt += (
            "\n\n【注意】对方问的是感受、评价或打算。"
            "用第一人称谈自己的想法是正常的，不因材料没写就判为史源问题。"
        )

    messages = [
        Message("system", REVIEWER_SYSTEM),
        Message("user", prompt),
    ]
    try:
        response = provider.chat(messages, temperature=temperature, max_tokens=300)
    except Exception:
        return Review(hypothetical=hypothetical, subjective=subjective)
    review = parse_review(response.text)
    review.hypothetical = hypothetical
    review.subjective = subjective
    return review


def parse_review(text: str) -> Review:
    if not text:
        return Review()

    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return Review(raw=text)
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return Review(raw=text)
    if not isinstance(data, dict):
        return Review(raw=text)

    issues = [
        str(item).strip()
        for item in (data.get("issues") or [])
        if str(item).strip()
    ]
    ok = data.get("ok")
    if not isinstance(ok, bool):
        ok = not issues
    severity = data.get("severity")
    if severity not in ("rewrite", "warn"):
        severity = "rewrite"
    if ok:
        severity = "rewrite"
    return Review(
        ok=ok,
        issues=issues[:MAX_ISSUES],
        advice=str(data.get("advice") or "").strip(),
        severity=severity,
        raw=text,
    )


def rewrite_instruction(review: Review, name: str) -> str:
    issues = "；".join(review.issues) or "有几处不妥"
    advice = (review.advice or "请改得更贴切。").strip()
    if advice and advice[-1] not in "。！？；":
        advice += "。"
    return (
        f"你上一段回答有问题：{issues}。{advice}"
        f"请仍以{name}的口吻重写这一段，只输出重写后的回答。"
        f"不要提书名、篇名和来源，不要解释改了什么，不要提审稿或修改。"
    )
