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

# 固定类目，避免模型自造措辞；detail 仍可保留具体说明
REVIEW_KINDS = {
    "impersonation": "冒认",
    "denial": "否认亲历",
    "out_of_character": "出戏",
    "contradiction": "矛盾",
    "unsourced": "无据",
    "format": "体裁",
    "anachronism": "现代",
}

# 校验引用时忽略标点空白，避免因全半角或断句差异误丢
_PUNCT = re.compile(
    r"[\s\u3000「」『』【】“”‘’\"'，。！？、；：（）()《》〈〉…—·．,.!?]"
)

MIN_QUOTE = 6


def _normalize(text: str) -> str:
    return _PUNCT.sub("", text or "")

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
「传闻」是后人的记述，记的往往就是回答者自己做过的事，只是来源不是他本人。
「他人传记中提及你」是别人传记里提到他。

逐条检查【待审回答】：
1. 冒认（impersonation）：把别人的事、别人的评价说成自己的经历
2. 否认亲历（denial）：把自己做过的事说成「据说」「听说」「不便认作亲历」
3. 出戏（out_of_character）：回答里直接出现书名、篇名，或「记载」「史书」「考据」「真伪」「版本」这类词
4. 矛盾（contradiction）：与前几轮自己的说法冲突
5. 无据（unsourced）：回答给出了材料未覆盖的具体数字、年份、不常见地名或独特事件，且听起来确凿
6. 体裁（format）：答非所问、大段复述原文、分点罗列
7. 现代（anachronism）：出现那个时代没有的事物或说法

每条问题必须带 quote：从【待审回答】里逐字复制的一句话，至少 6 个字。
quote 在【待审回答】里找不到对应句子的，就不要报这条。
没有把握的不要报。

以下不算问题：
- 回答者本人做过的事，即使只有「传闻」记载，用「我」说也是正常的
- 细节有异说时用「据说」「记不真切」，是恰当的
- 人物的字号、家世、官职、时代背景、笼统经历，即使材料未逐字出现，也不要提示
- 标为「你自己写的文字」的内容是本人作品，可以直接认领

分级：
"rewrite"：冒认、否认亲历、出戏、自相矛盾
"warn"：材料未覆盖的具体数字、年份、地名、独特事件，或轻微的体裁问题
同一回答两类都有时，用 "rewrite"。

只输出 JSON，不要代码块，不要多余文字：
{"ok": true, "issues": [], "advice": "", "severity": "rewrite"}
{"ok": false, "issues": [{"kind": "denial", "quote": "据说他不在家", "detail": "把自己做过的事推给据说"}], "advice": "这就是你做的，直接说「是我」", "severity": "rewrite"}
{"ok": false, "issues": [{"kind": "unsourced", "quote": "设了五色棒", "detail": "具体细节材料未覆盖"}], "advice": "不必展开具体细节", "severity": "warn"}

kind 只能取：impersonation、denial、out_of_character、contradiction、unsourced、format、anachronism。
写 detail 和 advice 时不要出现书名、篇名，也不要用「记载」「材料」「见于」「本传」「注」这类词，
一律用「传闻」「旁人说的」代替。advice 要短，像一条能直接照做的改写提示。"""


def person_names(entity: dict) -> list[str]:
    """名、字、号、庙号、谥号等，用于告诉审稿人这些称呼都指传主。"""
    names: list[str] = []
    name = (entity or {}).get("name")
    if name:
        names.append(str(name))
    for item in (entity or {}).get("aliases") or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            value = str(item[1]).strip()
        else:
            value = str(item).strip()
        if value and value not in names:
            names.append(value)
    return names


@dataclass
class Review:
    ok: bool = True
    issues: list[str] = field(default_factory=list)
    advice: str = ""
    severity: str = "rewrite"  # rewrite / warn
    hypothetical: bool = False
    subjective: bool = False
    raw: str = ""


@dataclass
class ReviewItem:
    kind: str = ""
    quote: str = ""
    detail: str = ""

    def text(self) -> str:
        detail = self.detail.strip()
        if detail:
            return detail
        return REVIEW_KINDS.get(self.kind, "") or "有问题"

    def grounded(self, answer: str) -> bool:
        quote = _normalize(self.quote)
        if len(quote) < MIN_QUOTE:
            return False
        return quote in _normalize(answer)


def _build_prompt(
    question: str,
    answer: str,
    context_text: str,
    history_text: str,
    identity: str = "",
) -> str:
    head = f"【人物】{identity}\n\n" if identity else ""
    return (
        head
        + f"【问题】\n{question}\n\n"
        f"【可用材料】\n{context_text or '（无）'}\n\n"
        f"【前几轮】\n{history_text or '（无）'}\n\n"
        f"【待审回答】\n{answer}\n\n"
        "每条问题都要带 quote，从【待审回答】里逐字复制，至少 6 个字；"
        "引不出原句的，就不要报这条。"
    )


def _identity(names: list[str] | None) -> str:
    if not names:
        return ""
    name = names[0]
    others = [n for n in names[1:] if n and n != name]
    text = f"回答者是{name}"
    if others:
        text += f"，材料里也称：{'、'.join(others)}"
    text += "。这些称呼，以及「公」「王」「帝」「上」这类尊称，若指传主，就是回答者本人。"
    return text


def review_answer(
    provider,
    *,
    question: str,
    answer: str,
    context_text: str = "",
    history_text: str = "",
    names: list[str] | None = None,
    temperature: float = 0.2,
) -> Review:
    """审一次；任何异常或解析失败都当通过，宁可漏检不误伤。"""
    if not answer:
        return Review()

    hypothetical = is_hypothetical(question)
    subjective = is_subjective(question)
    prompt = _build_prompt(
        question,
        answer,
        context_text,
        history_text,
        identity=_identity(names),
    )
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
    review = parse_review(response.text, answer=answer)
    review.hypothetical = hypothetical
    review.subjective = subjective
    return review


def parse_review(text: str, answer: str = "") -> Review:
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

    severity = data.get("severity")
    if severity not in ("rewrite", "warn"):
        severity = "rewrite"

    items: list[ReviewItem] = []
    plain: list[str] = []
    for raw in data.get("issues") or []:
        if isinstance(raw, str):
            # 旧格式，没有 quote 可校验，原样保留
            item = raw.strip()
            if item:
                plain.append(item)
            continue
        if not isinstance(raw, dict):
            continue
        entry = ReviewItem(
            kind=str(raw.get("kind") or "").strip(),
            quote=str(raw.get("quote") or "").strip(),
            detail=str(raw.get("detail") or "").strip(),
        )
        if not answer or severity == "warn":
            items.append(entry)
        elif entry.grounded(answer):
            items.append(entry)
        # 引用在回答里找不到：模型看错了，丢弃这条

    issues = plain + [item.text() for item in items]
    ok = not issues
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
        f"重写时不得改变做这件事的人，不得编造没有的情节；"
        f"细节拿不准就说「记不真切」，不要换一种说法。"
        f"整段口径要一致，不要一半「据说」一半「我亲历」。"
        f"不要提书名、篇名和来源，不要解释改了什么，不要提审稿或修改。"
    )
