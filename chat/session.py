"""对话会话：把 main.py 里的交互循环抽出来，供菜单和参数模式共用。"""

from __future__ import annotations

from chat.dialog import ChatTurn, PersonaChat
from chat.persona import STYLE_LABELS
from chat.review import (
    HYPOTHETICAL_TEXT,
    REVIEW_LABELS,
    SUBJECTIVE_TEXT,
    WARN_TEXT,
)

REVIEW_MODES = ["off", "on", "compare"]


def run_chat(
    entity: dict,
    provider,
    index,
    *,
    show_refs: bool = True,
    style: str = "mixed",
    script: str = "simp",
    max_chars: int = 300,
    review_mode: str = "compare",
    review_temperature: float = 0.2,
) -> None:
    name = entity.get("name", "")
    pending = ""

    def on_step(label: str) -> None:
        nonlocal pending
        pending = f"  [{label}中] …"
        print(f"\r{pending}", end="", flush=True)

    chat = PersonaChat(
        entity,
        provider,
        index=index,
        style=style,
        script=script,
        max_chars=max_chars,
        review_mode=review_mode,
        review_temperature=review_temperature,
        on_step=on_step,
    )

    print(f"扮演：{name}　|　{provider.name} / {provider.model}")
    print(
        f"RAG：{'开' if index else '关'}　依据：{'开' if show_refs else '关'}　"
        f"语体：{STYLE_LABELS.get(style, style)}　"
        f"审查：{REVIEW_LABELS.get(review_mode, review_mode)}"
    )
    print("输入 /help 查看命令")
    print()

    turn = 0
    while True:
        try:
            user = input(f"[{turn + 1}] 你 > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not user:
            continue
        if user.startswith("/"):
            cmd = user[1:].strip().lower()
            if cmd in ("quit", "q", "exit", "back"):
                break
            if cmd == "clear":
                chat.history.clear()
                turn = 0
                print("已清空对话历史。")
                continue
            if cmd == "refs":
                show_refs = not show_refs
                print(f"依据显示：{'开' if show_refs else '关'}")
                continue
            if cmd == "review":
                mode = chat.review_mode
                pos = REVIEW_MODES.index(mode) if mode in REVIEW_MODES else 0
                chat.review_mode = REVIEW_MODES[(pos + 1) % len(REVIEW_MODES)]
                print(f"审查：{REVIEW_LABELS[chat.review_mode]}")
                continue
            if cmd in ("help", "h", "?"):
                print(
                    "  /clear 清空历史   /refs 切换依据   "
                    "/review 切换审查   /quit 返回"
                )
                continue
            print("未知命令。")
            continue

        turn += 1
        try:
            result = chat.ask(user)
        except Exception as e:
            if pending:
                print("\r" + " " * 40 + "\r", end="", flush=True)
                pending = ""
            print(f"错误：{e}")
            turn -= 1
            continue

        if pending:
            print("\r" + " " * 40 + "\r", end="", flush=True)
            pending = ""

        _print_turn(name, result, chat.review_mode, show_refs)
        print()


def _warn_text(review) -> str:
    if review.hypothetical:
        return HYPOTHETICAL_TEXT
    if review.subjective:
        return SUBJECTIVE_TEXT
    return WARN_TEXT


def _print_turn(
    name: str,
    result: ChatTurn,
    review_mode: str,
    show_refs: bool,
) -> None:
    review = result.review

    if review_mode == "compare" and review is not None:
        print(f"{name}（原答）> {result.original}")
        if review.ok:
            print("  [通过] 未修改")
        elif review.severity == "warn":
            print(f"  [提示] {_warn_text(review)}")
        else:
            print(f"  [审查] {'；'.join(review.issues[:3])}")
            if not result.revised:
                print("  [改写失败] 保留原答")
        print(f"{name}（终答）> {result.text}")
    else:
        print(f"{name} > {result.text}")
        if review is not None and not review.ok:
            if review.severity == "warn":
                print(f"  [提示] {_warn_text(review)}")
            else:
                note = "[已修改]" if result.revised else "[改写失败] 保留原答"
                print(f"  {note}")

    if show_refs and result.refs:
        refs = "、".join(
            f"{h['book']}{h['chapter']}".rstrip() for h in result.refs[:2]
        )
        print(f"    [依据：{refs}]")
