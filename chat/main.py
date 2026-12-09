"""入口：无参数进菜单，带参数直接对话。

用法：
    python -m chat                     # 菜单（推荐）
    python -m chat -p 苏轼              # 直接扮演苏轼
    python -m chat deepseek -p 曹操     # 指定 provider
    python -m chat -p 苏轼 --no-rag     # 不用检索
"""

from __future__ import annotations

import argparse

from chat import prefs as prefs_store
from chat.dialog import load_index
from chat.llm.router import get_provider, load_config
from chat.persona import list_people, load_entity
from chat.session import run_chat


def main() -> int:
    parser = argparse.ArgumentParser(description="如果我是某某某 · 对话层")
    parser.add_argument("provider", nargs="?", help="provider 名称（ollama / deepseek）")
    parser.add_argument("--person", "-p", help="扮演的人物姓名")
    parser.add_argument("--no-rag", action="store_true", help="不使用 RAG 检索")
    args = parser.parse_args()

    # 没有指定人物：进入菜单
    if not args.person:
        from chat.menu import main_menu

        main_menu()
        return 0

    config = load_config()
    try:
        provider = get_provider(config, name=args.provider)
    except Exception as e:
        print(f"初始化失败：{e}")
        return 1

    entity = load_entity(args.person)
    if not entity:
        print(f"未找到人物：{args.person}")
        print("已收集：" + "、".join(list_people()))
        return 1

    prefs = prefs_store.load()
    script = prefs.get("script", "simp")

    index = None
    if not args.no_rag:
        try:
            index = load_index(entity.get("name", ""), script)
        except Exception as e:
            print(f"索引加载失败：{e}")

    run_chat(
        entity,
        provider,
        index,
        style=prefs.get("style", "mixed"),
        script=script,
        max_chars=int(config.get("max_chars", 300)),
        review_mode=prefs.get("review", "compare"),
        review_temperature=float(
            (config.get("review") or {}).get("temperature", 0.2)
        ),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
