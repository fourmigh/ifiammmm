"""单键菜单：人物选择 + 设置。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

from chat import prefs as prefs_store
from chat.character import (
    character_path,
    generate_character,
    load_character,
    save_character,
    verify_character,
)
from chat.character_eval import questions_for, run_blind_compare
from chat.character_review import (
    CharacterReview,
    feedback_text,
    review_character,
)
from chat.dialog import (
    DATA_DIR,
    build_index_for,
    find_export,
    index_path,
    load_index,
    normalize,
)
from chat.keys import getkey_lower
from chat.llm.router import get_provider, load_config
from chat.persona import STYLE_LABELS, list_people, load_entity
from chat.rag_fts import FtsIndex
from chat.review import REVIEW_LABELS
from chat.session import run_chat

COLLECTOR_DIR = Path(__file__).resolve().parent.parent / "collector"


# ------------------------------------------------------------------ 终端渲染


def _clear() -> None:
    if os.name == "nt":
        os.system("")
    print("\x1b[2J\x1b[H", end="")


def _width(text: str) -> int:
    total = 0
    for ch in text:
        total += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return total


def _pad(text: str, target: int) -> str:
    return text + " " * max(0, target - _width(text))


def _line(char: str = "─") -> str:
    return char * 62


def _header(title: str, subtitle: str = "") -> None:
    print(_line("═"))
    print(" " + title)
    if subtitle:
        print(" " + subtitle)
    print(_line("═"))


# ------------------------------------------------------------------ 状态


def _index_state(name: str, script: str = "simp") -> tuple[str, int]:
    db_path = index_path(name, script)
    if not db_path.exists():
        return "未索引", 0
    try:
        chunks = FtsIndex(db_path).stats()["chunks"]
    except Exception:
        return "索引损坏", 0
    if chunks == 0:
        return "空索引", 0
    return f"已索引 {chunks}", chunks


def _life_line(entity: dict) -> str:
    dynasty = entity.get("dynasty_birth") or ""
    if not dynasty or dynasty in ("未詳", "不详", "不詳"):
        dynasty = entity.get("dynasty") or ""
    if not dynasty or dynasty in ("未詳", "不详", "不詳"):
        dynasty = "?"

    birth = entity.get("birth") or ""
    death = entity.get("death") or ""
    if birth and death:
        span = f"{birth}–{death}"
    elif birth:
        span = f"{birth}–?"
    else:
        span = "生卒未详"
    return dynasty, span


# ------------------------------------------------------------------ 主菜单


def main_menu() -> None:
    config = load_config()
    prefs = prefs_store.load()

    while True:
        people = list_people()
        provider_key = prefs.get("provider") or config["llm"]["provider"]
        spec = config["llm"]["providers"].get(provider_key, {})
        model = spec.get("model", "?")

        script = prefs.get("script", "simp")

        _clear()
        _header("如果我是某某某 · 对话", "If I Am Moumoumou · Chat")
        print()
        print(
            f" 模型：{provider_key} / {model}　　RAG：{'开' if prefs.get('rag') else '关'}"
            f"　　{'简体' if script == 'simp' else '繁体'}"
        )
        print()

        if not people:
            print("  还没有收集任何人物。")
            print("  请先在 collector 里收集并导出。")
        else:
            for index, name in enumerate(people, 1):
                entity = load_entity(name) or {}
                dynasty, span = _life_line(entity)
                state, _chunks = _index_state(entity.get("name", name), script)
                label = entity.get("name", name)
                print(
                    f"  [{index}] "
                    + _pad(label, 10)
                    + _pad(dynasty, 6)
                    + _pad(span, 14)
                    + state
                )

        print()
        print(_line())
        print("  [D] 删除人物   [C] 收集新人物   [R] 为人物建索引")
        print("  [K] 角色卡     [S] 设置         [Q] 退出")
        print(" 按对应键执行 › ", end="", flush=True)
        key = getkey_lower()
        print()

        if key == "q":
            _clear()
            print(" 再见。")
            return

        if key == "d":
            _delete_flow(people)
            continue

        if key == "c":
            _auto_collect_flow(prefs)
            continue

        if key == "s":
            settings_menu(config, prefs)
            continue

        if key == "r":
            _build_index_flow(people)
            continue

        if key == "k":
            _character_flow(people, config, prefs)
            continue

        if key.isdigit():
            index = int(key) - 1
            if 0 <= index < len(people):
                _start_chat(people[index], config, prefs)


# ------------------------------------------------------------------ 删除


def _delete_flow(people: list[str]) -> None:
    if not people:
        _clear()
        _header("删除人物")
        print()
        print("  没有可删除的人物。")
        _pause()
        return

    _clear()
    _header("删除人物数据")
    print()
    for i, name in enumerate(people, 1):
        entity = load_entity(name) or {}
        print(f"  [{i}] {entity.get('name', name)}")
    print()
    print("  [Q] 返回")
    print(" 按对应键执行 › ", end="", flush=True)
    key = getkey_lower()
    print()

    if not key.isdigit():
        return
    index = int(key) - 1
    if not 0 <= index < len(people):
        return

    _confirm_delete(people[index])


def _confirm_delete(name: str) -> None:
    entity = load_entity(name) or {}
    real = entity.get("name", name)
    targets = _delete_targets(real)

    _clear()
    _header("确认删除")
    print()

    if not targets:
        print(f"  {real} 没有找到可删除的数据。")
        _pause()
        return

    total = sum(_size(t) for t in targets)
    print(f" 将删除 {real} 的全部数据：")
    print()
    for target in targets:
        print(f"   {_rel(target):42s} {_fmt_size(_size(target)):>9}")
    print()
    print(f"   合计 {_fmt_size(total)}")
    print()
    print(" 此操作不可撤销。")
    print()
    print("  [Y] 确认删除   [N] 取消")
    print(" 按对应键执行 › ", end="", flush=True)
    key = getkey_lower()
    print()

    if key != "y":
        print("  已取消。")
        _pause()
        return

    removed = 0
    for target in targets:
        try:
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
            removed += 1
        except OSError as e:
            print(f"  删除失败 {target.name}：{e}")

    print(f"  已删除 {real} 的 {removed} 项数据。")
    _pause()


def _delete_targets(name: str) -> list[Path]:
    targets: list[Path] = []

    out_dir = COLLECTOR_DIR / "out" / name
    if out_dir.exists():
        targets.append(out_dir)

    export_dir = COLLECTOR_DIR / "exports"
    if export_dir.exists():
        targets.extend(sorted(export_dir.glob(f"{name}-*.jsonl")))

    safe = normalize(name).replace("/", "_").replace("\\", "_")
    db_path = DATA_DIR / f"fts-{safe}.db"
    if db_path.exists():
        targets.append(db_path)

    return targets


def _size(path: Path) -> int:
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    for child in path.rglob("*"):
        if child.is_file():
            try:
                total += child.stat().st_size
            except OSError:
                pass
    return total


def _fmt_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / 1024 / 1024:.1f} MB"


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(COLLECTOR_DIR.parent))
    except ValueError:
        return str(path)


def _run_collector() -> None:
    script = COLLECTOR_DIR / "cli.py"
    if not script.exists():
        print(f"  未找到 {script}")
        _pause()
        return

    _clear()
    print("  启动收集程序 …")
    print()
    try:
        subprocess.run([sys.executable, "cli.py"], cwd=str(COLLECTOR_DIR))
    except Exception as e:
        print(f"  启动失败：{e}")
        _pause()
        return

    print()
    print(" 收集程序已退出，按任意键返回 …", end="", flush=True)
    getkey_lower()
    print()


def _auto_collect_flow(prefs: dict) -> None:
    """输入姓名 → 调用 collector --auto → 自动建两套索引。"""
    _clear()
    _header("收集新人物")
    print()
    name = input(" 请输入人物姓名（Q 取消）> ").strip()
    if not name or name.lower() in ("q", "quit", "exit"):
        return

    script_path = COLLECTOR_DIR / "cli.py"
    if not script_path.exists():
        print(f"  未找到 {script_path}")
        _pause()
        return

    print()
    print(" 正在收集，请稍候 …")
    print()
    try:
        subprocess.run(
            [sys.executable, "cli.py", "--auto", name],
            cwd=str(COLLECTOR_DIR),
        )
    except Exception as e:
        print(f"  收集失败：{e}")
        _pause()
        return

    entity = load_entity(name)
    if not entity:
        print()
        print("  未找到刚收集的人物，跳过建索引。")
        _pause()
        return

    real = entity.get("name", name)
    print()
    for script, label in (("simp", "简"), ("trad", "繁")):
        print(f"  正在建索引（{label}）…", end="", flush=True)
        try:
            result = build_index_for(real, script)
        except Exception as e:
            print(f"\r  建索引（{label}）失败：{e}")
            continue
        print(f"\r  建索引（{label}）完成：{result['chunks']} 块")

    print()
    _pause("按任意键返回 …")


def _start_chat(name: str, config: dict, prefs: dict) -> None:
    entity = load_entity(name)
    if not entity:
        print(f"  无法读取 {name} 的资料。")
        return

    provider_key = prefs.get("provider")
    try:
        provider = get_provider(config, name=provider_key)
    except Exception as e:
        print(f"  初始化模型失败：{e}")
        _pause()
        return

    real = entity.get("name", name)
    script = prefs.get("script", "simp")
    index = None
    if prefs.get("rag"):
        try:
            index = load_index(real, script)
        except Exception:
            index = None

    # 开启了 RAG 但没有索引：提示先收集或建索引
    if prefs.get("rag") and index is None:
        _clear()
        _header("尚未就绪")
        print()
        print(f"  {real} 还没有可用的检索索引。")
        print("  可能是还没导出资料，或者还没建索引。")
        print()
        print("  [C] 去收集   [D] 直接对话（无检索）   [Q] 返回")
        print(" 按对应键执行 › ", end="", flush=True)
        key = getkey_lower()
        print()

        if key == "c":
            _auto_collect_flow(prefs)
            return
        if key != "d":
            return

    _clear()
    run_chat(
        entity,
        provider,
        index,
        show_refs=bool(prefs.get("show_refs", True)),
        style=prefs.get("style", "mixed"),
        script=script,
        max_chars=int(config.get("max_chars", 300)),
        review_mode=prefs.get("review", "off"),
        review_temperature=float(
            (config.get("review") or {}).get("temperature", 0.2)
        ),
    )
    print()
    print(" 按任意键返回菜单 …", end="", flush=True)
    getkey_lower()
    print()


# ------------------------------------------------------------------ 建索引


def _build_index_flow(people: list[str]) -> None:
    def missing(name: str) -> bool:
        real = (load_entity(name) or {}).get("name", name)
        return (
            _index_state(real, "simp")[1] == 0
            or _index_state(real, "trad")[1] == 0
        )

    pending = [name for name in people if missing(name)]
    if not pending:
        _clear()
        _header("建索引")
        print()
        print("  所有人物都已建好索引（简 / 繁）。")
        _pause()
        return

    _clear()
    _header("为人物建索引")
    print()
    for i, name in enumerate(pending, 1):
        entity = load_entity(name) or {}
        print(f"  [{i}] {entity.get('name', name)}")
    print()
    print("  [A] 全部   [Q] 返回")
    print(" 按对应键执行 › ", end="", flush=True)
    key = getkey_lower()
    print()

    if key == "q":
        return

    if key == "a":
        targets = pending
    elif key.isdigit():
        index = int(key) - 1
        if not 0 <= index < len(pending):
            return
        targets = [pending[index]]
    else:
        return

    for name in targets:
        entity = load_entity(name) or {}
        real = entity.get("name", name)
        for script, label in (("simp", "简"), ("trad", "繁")):
            if _index_state(real, script)[1] > 0:
                continue
            print(f"  {real}（{label}）：正在建索引 …", end="", flush=True)
            try:
                result = build_index_for(real, script)
            except Exception as e:
                print(f"\r  {real}（{label}）：失败（{e}）")
                continue
            print(f"\r  {real}（{label}）：完成 {result['chunks']} 块")

    _pause()


# ------------------------------------------------------------------ 角色卡


def _clear_line() -> None:
    print("\r" + " " * 100 + "\r", end="", flush=True)


def _status(text: str) -> None:
    _clear_line()
    print(text, end="", flush=True)


_NO_LINE_START = "，。、；：！？）」』”’》】…"


def _wrap_text(text: str, width: int = 74, indent: str = "") -> list[str]:
    """按终端显示宽度折行，续行加 indent；标点不落在行首。"""
    lines: list[str] = []
    current = ""
    current_width = 0
    for ch in text:
        w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if current and current_width + w > width and ch not in _NO_LINE_START:
            lines.append(current)
            current = indent
            current_width = _width(indent)
        current += ch
        current_width += w
    if current or not lines:
        lines.append(current)
    return lines


def _character_flow(people: list[str], config: dict, prefs: dict) -> None:
    if not people:
        _clear()
        _header("角色卡")
        print()
        print("  还没有收集任何人物。")
        _pause()
        return

    _clear()
    _header("角色卡")
    print()
    for i, name in enumerate(people, 1):
        entity = load_entity(name) or {}
        real = entity.get("name", name)
        data = load_character(entity)
        traits = data.get("traits") or []
        if traits:
            state = f"已生成 · {len(traits)} 条"
        elif data.get("goal"):
            state = "已生成"
        else:
            state = "未生成"
        print(f"  [{i}] " + _pad(real, 10) + state)
    print()
    print("  [Q] 返回")
    print(" 按对应键执行 › ", end="", flush=True)
    key = getkey_lower()
    print()

    if not key.isdigit():
        return
    index = int(key) - 1
    if not 0 <= index < len(people):
        return

    _character_detail(people[index], config, prefs)


def _print_card_body(card: dict, checks: dict) -> None:
    traits = card.get("traits") or []
    goal = card.get("goal") or ""
    print("  [你是谁]")
    if traits:
        for trait in traits:
            print(f"   - {trait}")
            check = checks.get(trait)
            if check is None:
                continue
            if check.status == "none":
                line = "      依据 [无依据]"
            else:
                line = f"      依据 [{check.label}]：{check.quote}"
            for part in _wrap_text(line, width=74, indent=" " * 12):
                print(part)
    else:
        print("   （未写）")
    print("  [你要什么]")
    print(f"   - {goal}" if goal else "   （未写）")


def _print_character_review(review: CharacterReview) -> None:
    print()
    if not review.available:
        print("  独立评审：[未取得意见]")
        return
    score = f"{review.score} 分 · " if review.score is not None else ""
    verdict = "通过" if review.ok else "建议修改"
    print(f"  独立评审：{score}{verdict}")
    for issue in review.issues:
        for part in _wrap_text("   - " + issue.text(), width=74, indent="     "):
            print(part)
    if review.advice:
        for part in _wrap_text("   总评：" + review.advice, width=74, indent="        "):
            print(part)


def _character_detail(name: str, config: dict, prefs: dict) -> None:
    entity = load_entity(name)
    if not entity:
        print(f"  无法读取 {name} 的资料。")
        _pause()
        return
    real = entity.get("name", name)
    path = character_path(entity)

    while True:
        data = load_character(entity)
        traits = data.get("traits") or []
        goal = data.get("goal") or ""
        has_card = bool(traits or goal)
        checks = verify_character(entity, data) if has_card else {}

        _clear()
        _header(f"角色卡 · {real}")
        print()
        if has_card:
            _print_card_body(data, checks)
            if path is not None:
                print(f"\n  文件：{_rel(path)}")
            print()
            print("  [G] 重新生成   [T] 盲评（无卡 vs 当前卡）   [Q] 返回")
        else:
            print("  还没有角色卡，将根据正史本传生成。")
            print()
            print("  [G] 生成   [Q] 返回")
        print(" 按对应键执行 › ", end="", flush=True)
        key = getkey_lower()
        print()

        if key == "g":
            _generate_preview_flow(entity, config, prefs)
            return
        if key == "t" and has_card:
            _blind_eval_flow(
                entity,
                config,
                prefs,
                first=("无卡", {}),
                second=("当前卡", data),
            )
            continue
        return


def _generate_preview_flow(entity: dict, config: dict, prefs: dict) -> None:
    real = entity.get("name", "")
    provider_key = prefs.get("provider") or config["llm"]["provider"]
    spec = config["llm"]["providers"].get(provider_key, {})
    model = spec.get("model", "?")
    old_card = load_character(entity)
    had_card = bool(old_card.get("traits") or old_card.get("goal"))

    try:
        provider = get_provider(config, name=provider_key)
    except Exception as e:
        print(f"  初始化模型失败：{e}")
        _pause()
        return

    result: dict | None = None
    checks: dict = {}
    review = CharacterReview(available=False)
    feedback = ""
    old_label = "旧卡" if had_card else "无卡"

    while True:
        if result is None:
            _status(f"  正在生成角色卡（{provider_key} / {model}）…")
            result = generate_character(entity, provider, feedback=feedback)
            if not result or not (result.get("traits") or result.get("goal")):
                _clear_line()
                print("  生成失败：未找到正史本传，或模型调用 / 输出解析失败")
                if had_card:
                    print("  原角色卡保持不变。")
                _pause()
                return

            _status("  正在核对依据…")
            checks = verify_character(entity, result)
            _status("  正在独立评审…")
            review = review_character(entity, result, provider, checks)
            _clear_line()

            old_now = load_character(entity)
            old_label = (
                "旧卡"
                if (old_now.get("traits") or old_now.get("goal"))
                else "无卡"
            )
            feedback = feedback_text(checks, review)

        _clear()
        _header(f"角色卡预览 · {real}（尚未保存）")
        print()
        _print_card_body(result, checks)
        _print_character_review(review)
        print()
        print("  [S] 保存")
        print("  [G] 按评审意见重试" if feedback else "  [G] 重新生成")
        print(f"  [T] 盲评（{old_label} vs 新卡）")
        print("  [Q] 放弃")
        print(" 按对应键执行 › ", end="", flush=True)
        key = getkey_lower()
        print()

        if key == "s":
            try:
                saved = save_character(entity, result)
            except OSError as e:
                print(f"  保存失败：{e}")
                _pause()
                return
            print(f"  角色卡已保存：{_rel(saved) if saved else '（未知路径）'}")
            _pause()
            return
        if key == "q":
            print("  已放弃，原角色卡未改动。")
            _pause()
            return
        if key == "t":
            old_now = load_character(entity)
            has_old = bool(old_now.get("traits") or old_now.get("goal"))
            _blind_eval_flow(
                entity,
                config,
                prefs,
                first=("旧卡", old_now) if has_old else ("无卡", {}),
                second=("新卡", result),
            )
            continue
        if key == "g":
            result = None
            continue


def _print_side_answer(side: str, text: str) -> None:
    parts = _wrap_text(text or "", width=70, indent=" " * 8)
    print(f"    {side} > " + parts[0])
    for part in parts[1:]:
        print(part)


def _blind_eval_flow(
    entity: dict,
    config: dict,
    prefs: dict,
    *,
    first: tuple[str, dict],
    second: tuple[str, dict],
) -> None:
    real = entity.get("name", "")
    questions = questions_for(real)
    provider_key = prefs.get("provider") or config["llm"]["provider"]
    spec = config["llm"]["providers"].get(provider_key, {})
    model = spec.get("model", "?")
    style = prefs.get("style", "mixed")
    script = prefs.get("script", "simp")

    _clear()
    _header(f"盲评对比 · {real}")
    print()
    print(f"  对比：{first[0]} / {second[0]}（A / B 顺序随机）")
    print(f"  题库：{len(questions)} 题")
    print(f"  模型：{provider_key} / {model}")
    print(f"  共需约 {len(questions) * 2} 次模型调用。")
    print()
    print("  [Y] 开始   [N] 返回")
    print(" 按对应键执行 › ", end="", flush=True)
    key = getkey_lower()
    print()
    if key != "y":
        return

    try:
        provider = get_provider(config, name=provider_key)
    except Exception as e:
        print(f"  初始化模型失败：{e}")
        _pause()
        return

    index = None
    if prefs.get("rag"):
        try:
            index = load_index(real, script)
        except Exception:
            index = None

    def on_progress(side: str, i: int, total: int) -> None:
        _status(f"  正在测试 {side} 版（{i}/{total}）…")

    _status("  正在测试两版角色卡，请稍候 …")
    try:
        result = run_blind_compare(
            entity,
            provider,
            index,
            first,
            second,
            questions,
            style=style,
            script=script,
            max_chars=int(config.get("max_chars", 300)),
            on_progress=on_progress,
        )
    except Exception as e:
        _clear_line()
        print(f"  盲评失败：{e}")
        _pause()
        return
    _clear_line()

    _clear()
    _header(f"盲评对比 · {real}（A / B 未揭晓）")
    print()
    for i, question in enumerate(questions):
        print(f"  [{i + 1}] {question}")
        _print_side_answer("A", result["a_answers"][i])
        _print_side_answer("B", result["b_answers"][i])
        print()
    print("  按任意键揭晓 A / B 对应 …", end="", flush=True)
    getkey_lower()
    print()
    print()
    print(f"  A = {result['a_label']}　　B = {result['b_label']}")
    print()
    _pause("按任意键返回 …")


# ------------------------------------------------------------------ 设置


def settings_menu(config: dict, prefs: dict) -> None:
    providers = list(config["llm"]["providers"].keys())
    styles = ["classical", "mixed", "vernacular"]

    while True:
        current = prefs.get("provider") or config["llm"]["provider"]
        spec = config["llm"]["providers"].get(current, {})
        style = prefs.get("style", "mixed")
        script = prefs.get("script", "simp")
        review = prefs.get("review", "off")

        _clear()
        _header("设置")
        print()
        print(f"  [1] 模型　　　{current} / {spec.get('model', '?')}")
        print(f"  [2] RAG　　　 {'开' if prefs.get('rag') else '关'}")
        print(f"  [3] 依据显示　{'开' if prefs.get('show_refs') else '关'}")
        print(f"  [4] 语体　　　{STYLE_LABELS.get(style, style)}")
        print(f"  [5] 字体　　　{'简体' if script == 'simp' else '繁体'}")
        print(f"  [6] 审查　　　{REVIEW_LABELS.get(review, review)}")
        print()
        print("  [Q] 返回")
        print(" 按对应键执行 › ", end="", flush=True)
        key = getkey_lower()
        print()

        if key == "q":
            prefs_store.save(prefs)
            return

        if key == "1":
            try:
                index = providers.index(current)
            except ValueError:
                index = 0
            prefs["provider"] = providers[(index + 1) % len(providers)]
            prefs_store.save(prefs)

        elif key == "2":
            prefs["rag"] = not prefs.get("rag", True)
            prefs_store.save(prefs)

        elif key == "3":
            prefs["show_refs"] = not prefs.get("show_refs", True)
            prefs_store.save(prefs)

        elif key == "4":
            try:
                index = styles.index(style)
            except ValueError:
                index = 0
            prefs["style"] = styles[(index + 1) % len(styles)]
            prefs_store.save(prefs)

        elif key == "5":
            prefs["script"] = "trad" if script == "simp" else "simp"
            prefs_store.save(prefs)

        elif key == "6":
            modes = ["off", "on", "compare"]
            pos = modes.index(review) if review in modes else 0
            prefs["review"] = modes[(pos + 1) % len(modes)]
            prefs_store.save(prefs)


# ------------------------------------------------------------------ 工具


def _pause(message: str = "按任意键继续 …") -> None:
    print(f" {message}", end="", flush=True)
    getkey_lower()
    print()
