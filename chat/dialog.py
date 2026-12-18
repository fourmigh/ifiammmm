"""对话编排：人格档案 + RAG 检索 + LLM。"""

from __future__ import annotations

import json
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path

warnings.filterwarnings("ignore", category=UserWarning)

try:
    from zhconv import convert as _zh
except ImportError:
    _zh = None

from chat.character import load_character
from chat.guard import check_question, check_response, retry_instruction
from chat.llm.base import LLMResponse, Message
from chat.persona import AVOID_UNKNOWN, build_persona
from chat.rag_fts import keywords
from chat.review import Review, person_names, review_answer, rewrite_instruction

EXPORT_DIR = Path(__file__).resolve().parent.parent / "collector" / "exports"
DATA_DIR = Path(__file__).resolve().parent / "data"

ROLE_LABELS = {
    "biography": "你的本传",
    "mention": "他人传记中提及你",
    "work": "你自己写的文字",
    "unofficial": "传闻",
    "note": "传闻",
}


@dataclass
class ChatTurn:
    """一轮对话：审查前的回答、最终回答、依据、审查结论。"""

    text: str
    original: str
    refs: list[dict] = field(default_factory=list)
    review: Review | None = None
    revised: bool = False


def normalize(text: str) -> str:
    if _zh is None or not text:
        return text
    return _zh(text, "zh-cn")


SCRIPT_LABELS = {"simp": "简", "trad": "繁"}


def find_export(name: str, script: str = "simp") -> Path | None:
    if not EXPORT_DIR.exists():
        return None
    target = normalize(name)
    suffix = "-简体.jsonl" if script == "simp" else "-繁体.jsonl"
    for path in EXPORT_DIR.glob("*.jsonl"):
        if not path.name.endswith(suffix):
            continue
        stem = path.name[: -len(suffix)]
        if normalize(stem) == target:
            return path
    return None


def index_path(name: str, script: str = "simp") -> Path:
    safe = normalize(name).replace("/", "_").replace("\\", "_")
    label = SCRIPT_LABELS.get(script, "简")
    return DATA_DIR / f"fts-{safe}-{label}.db"


def build_index_for(name: str, script: str = "simp") -> dict:
    from chat.rag_fts import FtsIndex

    export = find_export(name, script)
    if not export:
        raise FileNotFoundError(f"未找到导出文件：{name}（{script}）")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return FtsIndex(index_path(name, script)).build(export)


DODGE_PATTERN = re.compile(
    r"(没听说过|不知道|不清楚|未之闻|不得而知|未曾听闻|记不得|说不好)"
)


def _is_dodge(text: str) -> bool:
    """上下文有内容时，短促的「不知道」说明没利用检索。"""
    return len(text) < 20 and bool(DODGE_PATTERN.search(text))


PROPER_FLAGS = {"nr", "ns", "nt", "nz"}


def _proper_nouns(text: str) -> list[str]:
    """取查询里的专有名词，用于过滤依据。"""
    if not text:
        return []
    try:
        import jieba.posseg as pseg
    except ImportError:
        return []
    return [
        w for w, flag in pseg.cut(text) if flag in PROPER_FLAGS and len(w) >= 2
    ]


def _to_trad(text: str) -> str:
    if _zh is None or not text:
        return text
    return _zh(text, "zh-hant")


def _trim_response(text: str, limit: int) -> str:
    """超长回答截断到最近的句末标点。"""
    if limit <= 0 or len(text) <= limit:
        return text

    cut = text[:limit]
    for mark in ("。", "！", "？", "；", "\n"):
        pos = cut.rfind(mark)
        if pos >= limit * 0.4:
            return cut[: pos + 1].rstrip()
    return cut.rstrip() + "…"


def _history_text(history: list[Message], limit: int = 4) -> str:
    """把最近几轮对话拼成审稿人可读的文本。"""
    lines: list[str] = []
    for message in history[-limit:]:
        if message.role == "user":
            lines.append(f"对方：{message.content}")
        elif message.role == "assistant":
            lines.append(f"你：{message.content}")
    return "\n".join(lines)


class PersonaChat:
    def __init__(
        self,
        entity: dict,
        provider,
        *,
        index=None,
        top_k: int = 4,
        history_limit: int = 6,
        style: str = "mixed",
        script: str = "simp",
        max_chars: int = 300,
        review_mode: str = "off",
        review_temperature: float = 0.2,
        character: dict | None = None,
        on_step=None,
    ) -> None:
        self.entity = entity
        self.provider = provider
        self.index = index
        self.top_k = top_k
        self.history_limit = history_limit
        self.history: list[Message] = []
        self.style = style
        self.script = script
        self.max_chars = max_chars
        self.review_mode = review_mode
        self.review_temperature = review_temperature
        self.on_step = on_step
        # 显式传 {} 表示不用角色卡，便于对比；传 None 则自动读取 character.json
        self.character = load_character(entity) if character is None else character
        self.system = build_persona(
            entity, style=style, script=script, character=self.character
        )

    def ask(self, question: str) -> ChatTurn:
        name = self.entity.get("name", "")
        messages: list[Message] = [Message("system", self.system)]
        context = ""

        # 问题里出现现代事物时，先提醒模型守住知识边界
        question_issues = check_question(question)
        if question_issues:
            messages.append(
                Message(
                    "system",
                    f"对方提到了「{'、'.join(question_issues)}」，这超出你所知的时代。"
                    f"若无法理解，就用人物口吻说「{AVOID_UNKNOWN.get(self.style, AVOID_UNKNOWN['mixed'])}」，不要解释现代事物。",
                )
            )

        context_items: list[dict] = []
        seen: set[tuple] = set()
        hits: list[dict] = []
        search_query = question

        if self.index is not None:
            # 本传常驻，保证官职、经历类问题有据可依
            try:
                for item in self.index.biography_chunks(
                    limit=1, person=self.entity.get("name")
                ):
                    key = (item.get("book"), item.get("chunk"))
                    if key in seen:
                        continue
                    seen.add(key)
                    context_items.append(item)
            except Exception:
                pass

            # 指代消解：短问句（如「那他是怎么死的」）没有关键词，拼上一轮问题
            if not keywords(question):
                prev_user = next(
                    (m.content for m in reversed(self.history) if m.role == "user"),
                    "",
                )
                if prev_user:
                    search_query = f"{prev_user} {question}"

            try:
                hits = self.index.search(
                    search_query,
                    top_k=self.top_k,
                    person=self.entity.get("name"),
                )
            except Exception:
                hits = []

            for item in hits:
                key = (item.get("book"), item.get("chunk"))
                if key in seen:
                    continue
                seen.add(key)
                context_items.append(item)

        if context_items:
            context = "\n\n".join(
                f"【{ROLE_LABELS.get(item['role'], '相关记载')}】{item['text']}"
                for item in context_items
            )
            role_hint = (
                "标为「他人传记中提及你」的内容，是别人传记里提到你，不是你的自述；"
                "不要把其中他人的事迹当成你自己的经历。"
                "回答时只提炼要点，不要大段复述原文。"
                "不要提及书名、卷次，也不要评论这些记载的真伪。"
                "这些说法都是你听过的，可以承认、否认或反驳，但不要说「没听说过」。"
                "标为「传闻」的内容多是记你做过的事；你自己做的，就直接说「我」，不要改成「据说」。"
                "只有细节有异说时，才说「据说」「记不真切」。"
                "只取与问题相关的部分，忽略无关内容。"
            )
            if self.style == "vernacular":
                hint = (
                    "以下原文是文言，只提取事实（谁、何时、何地、做了什么），"
                    "不要模仿它的文风，也不要用文言句式。"
                )
            elif self.style == "mixed":
                hint = "以下原文可参考，用浅近的白话为主作答，不要大段照抄。"
            else:
                hint = "以下是你自己的文字与相关记载，可据以作答。"
            messages.append(Message("system", f"{hint}\n{role_hint}\n\n{context}"))

        messages.extend(self.history[-self.history_limit :])
        messages.append(Message("user", question))

        response = self.provider.chat(messages, temperature=0.8)
        response.text = _trim_response(response.text, self.max_chars)

        # 上下文里有内容，却回答「不知道」：重试，要求依据上下文
        if context_items and _is_dodge(response.text):
            response = self._retry(
                messages,
                response,
                "上下文里有与问题相关的内容，请据此回答，不要说「不知道」「没听说过」。"
                "如果内容只是传闻，就按你的立场承认、否认或反驳。",
                reject=_is_dodge,
            )

        # 出戏检测：有问题则重试一次
        issues = check_response(response.text, style=self.style)
        if issues:
            response = self._retry(
                messages,
                response,
                retry_instruction(name, issues, self.style),
                reject=lambda text: bool(check_response(text, style=self.style)),
            )

        original = response.text
        review: Review | None = None
        revised = False

        # 审查：独立审稿人查史源、出戏、矛盾、无据；有问题让本人重写一次
        if self.review_mode != "off" and context_items:
            if self.on_step:
                self.on_step("审查")
            review = review_answer(
                self.provider,
                question=question,
                answer=original,
                context_text=context,
                history_text=_history_text(self.history),
                names=person_names(self.entity),
                temperature=self.review_temperature,
            )
            # 假设或主观问题不改写，避免把「我会……」改成「听说……」
            if (review.hypothetical or review.subjective) and review.severity == "rewrite":
                review.severity = "warn"

            if not review.ok and review.severity == "rewrite":
                if self.on_step:
                    self.on_step("改写")
                rewritten = self._retry(
                    messages,
                    response,
                    rewrite_instruction(review, name),
                    reject=lambda text: bool(
                        check_response(text, style=self.style)
                    ),
                )
                if rewritten is not response:
                    response = rewritten
                    revised = True

        final = response.text
        if self.script == "trad":
            final = _to_trad(final)
            original = _to_trad(original)

        self.history.append(Message("user", question))
        self.history.append(Message("assistant", final))

        # 依据按 (书, 角色) 去重，本传优先；非本传只在含专有名词时显示
        refs: list[dict] = []
        seen_books: set[tuple[str, str]] = set()
        proper = _proper_nouns(search_query)
        for item in context_items:
            book = item.get("book", "")
            role = item.get("role", "")
            key = (book, role)
            if key in seen_books:
                continue
            if role not in ("biography", "note"):
                if not proper:
                    continue
                if not any(p in item.get("text", "") for p in proper):
                    continue
            seen_books.add(key)
            display = dict(item)
            if role == "note":
                display["book"] = f"{book}注"
            refs.append(display)
        return ChatTurn(
            text=final,
            original=original,
            refs=refs,
            review=review,
            revised=revised,
        )

    def _retry(
        self,
        messages: list[Message],
        response: LLMResponse,
        instruction: str,
        *,
        reject,
    ) -> LLMResponse:
        """带上重试指令再生成一次；仍不合格则保留原回答。"""
        retry_messages = messages + [
            Message("assistant", response.text),
            Message("system", instruction),
        ]
        try:
            retried = self.provider.chat(retry_messages, temperature=0.7)
            retried.text = _trim_response(retried.text, self.max_chars)
            if not reject(retried.text):
                return retried
        except Exception:
            pass
        return response


def load_index(name: str, script: str = "simp"):
    """加载已建好的 FTS 索引；不存在则返回 None。"""
    from chat.rag_fts import FtsIndex

    db_path = index_path(name, script)
    if not db_path.exists():
        return None

    return FtsIndex(db_path)
