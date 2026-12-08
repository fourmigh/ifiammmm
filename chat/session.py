"""对话会话：把 main.py 里的交互循环抽出来，供菜单和参数模式共用。"""

from __future__ import annotations

from chat.dialog import PersonaChat
from chat.llm.base import Message
from chat.persona import STYLE_LABELS


def run_chat(
    entity: dict,
    provider,
    index,
    *,
    show_refs: bool = True,
    style: str = "mixed",
    script: str = "simp",
    max_chars: int = 300,
) -> None:
    name = entity.get("name", "")
    chat = PersonaChat(
        entity,
        provider,
        index=index,
        style=style,
        script=script,
        max_chars=max_chars,
    )

    print(f"扮演：{name}　|　{provider.name} / {provider.model}")
    print(
        f"RAG：{'开' if index else '关'}　依据：{'开' if show_refs else '关'}　语体：{STYLE_LABELS.get(style, style)}"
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
            if cmd in ("help", "h", "?"):
                print("  /clear 清空历史   /refs 切换依据   /quit 返回")
                continue
            print("未知命令。")
            continue

        turn += 1
        try:
            response, hits = chat.ask(user)
        except Exception as e:
            print(f"错误：{e}")
            turn -= 1
            continue

        print(f"{name} > {response.text}")
        if show_refs and hits:
            refs = "、".join(f"{h['book']}{h['chapter']}".rstrip() for h in hits[:2])
            print(f"    [依据：{refs}]")
        print()
