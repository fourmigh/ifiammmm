"""角色卡盲评：用固定题库分别跑两版角色卡，随机标为 A / B。

盲评只负责生成两版回答并随机分配标签，不自动判断谁更好；
揭晓对应关系后由人决定。
"""

from __future__ import annotations

import random

from chat.dialog import PersonaChat
from chat.persona import normalize

# 按人物定制的题库；键用简体姓名
PERSON_QUESTIONS: dict[str, list[str]] = {
    "曹操": [
        "你后悔杀孔融吗？",
        "你为什么杀吕伯奢一家？",
        "你有去刺杀董卓吗？",
        "那为什么我听说你去刺杀他了？",
        "有人说你多疑，你认吗？",
        "你怎么看袁绍这个人？",
        "你迎奉天子，是忠还是挟？",
        "如果重来一次，你还会放走刘备吗？",
    ],
}

# 其他人物默认用通用题库
GENERIC_QUESTIONS = [
    "你是什么人？请自报姓名和字号。",
    "你这一生最得意的事是什么？",
    "你这一生最后悔的事是什么？",
    "有人说你做过一件你没做过的事，你会怎么回应？",
    "你觉得自己最大的毛病是什么？",
    "你最看得上谁？为什么？",
    "你最看不起谁？为什么？",
    "如果重来一次，你会改变哪一件事？",
]


def questions_for(name: str) -> list[str]:
    target = normalize(name or "")
    for key, questions in PERSON_QUESTIONS.items():
        if normalize(key) == target:
            return list(questions)
    return list(GENERIC_QUESTIONS)


def ask_with_card(
    entity: dict,
    provider,
    index,
    card: dict,
    questions: list[str],
    *,
    style: str = "mixed",
    script: str = "simp",
    max_chars: int = 300,
    on_progress=None,
) -> list[str]:
    """用一张角色卡连续回答固定题目（独立会话，审查关闭）。"""
    chat = PersonaChat(
        entity,
        provider,
        index=index,
        style=style,
        script=script,
        max_chars=max_chars,
        review_mode="off",
        character=card,
    )
    answers: list[str] = []
    total = len(questions)
    for i, question in enumerate(questions, 1):
        if on_progress is not None:
            on_progress(i, total)
        try:
            turn = chat.ask(question)
            answers.append(turn.text)
        except Exception as e:
            answers.append(f"（错误：{e}）")
    return answers


def run_blind_compare(
    entity: dict,
    provider,
    index,
    first: tuple[str, dict],
    second: tuple[str, dict],
    questions: list[str],
    *,
    style: str = "mixed",
    script: str = "simp",
    max_chars: int = 300,
    on_progress=None,
) -> dict:
    """first / second 为 (显示标签, 角色卡 dict)；随机决定 A / B。

    返回 {"a_label", "b_label", "a_answers", "b_answers"}。
    """
    entries = [first, second]
    random.shuffle(entries)
    (a_label, a_card), (b_label, b_card) = entries

    def progress(side: str):
        def callback(i: int, total: int) -> None:
            if on_progress is not None:
                on_progress(side, i, total)

        return callback

    a_answers = ask_with_card(
        entity,
        provider,
        index,
        a_card,
        questions,
        style=style,
        script=script,
        max_chars=max_chars,
        on_progress=progress("A"),
    )
    b_answers = ask_with_card(
        entity,
        provider,
        index,
        b_card,
        questions,
        style=style,
        script=script,
        max_chars=max_chars,
        on_progress=progress("B"),
    )
    return {
        "a_label": a_label,
        "b_label": b_label,
        "a_answers": a_answers,
        "b_answers": b_answers,
    }
