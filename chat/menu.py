"""单键菜单：人物选择 + 设置。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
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


BATCH_SIZE = 3
SCORE_CLOSE = 5


@dataclass
class CardCandidate:
    """预览会话里的一张候选角色卡；number=0 且 is_current 表示已保存的当前卡。"""

    card: dict
    checks: dict
    review: CharacterReview
    number: int = 0
    is_current: bool = False

    @property
    def blocking_count(self) -> int:
        return len(self.review.blocking) if self.review.available else 99

    @property
    def notes_count(self) -> int:
        return len(self.review.notes) if self.review.available else 0

    @property
    def evidence_bad(self) -> int:
        return sum(1 for check in self.checks.values() if check.status != "ok")

    @property
    def evidence_ok(self) -> int:
        return sum(1 for check in self.checks.values() if check.status == "ok")

    @property
    def trait_count(self) -> int:
        return len(self.card.get("traits") or [])

    def rank_key(self) -> tuple:
        reviewed = 0 if self.review.available else 1
        score = self.review.score if self.review.score is not None else -1
        return (
            reviewed,
            self.blocking_count,
            self.evidence_bad,
            -score,
            self.notes_count,
            self.number,
        )


def _rank_candidates(candidates: list[CardCandidate]) -> list[CardCandidate]:
    return sorted(candidates, key=lambda c: c.rank_key())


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
        print("  新候选独立评审：[未取得意见]")
        return
    score = f" · {review.score} 分" if review.score is not None else ""
    if review.ok:
        print(f"  新候选独立评审：[通过]{score}")
    else:
        print(
            f"  新候选独立评审：[需修改] {len(review.blocking)} 处硬问题{score}"
        )
    for issue in review.blocking:
        for part in _wrap_text("   - " + issue.text(), width=74, indent="     "):
            print(part)
    for note in review.notes:
        for part in _wrap_text("   提示：" + note.text(), width=74, indent="        "):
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
            print("  [G] 重新生成   [M] 多抽 3 张候选")
            print("  [T] 盲评（无卡 vs 当前卡）   [Q] 返回")
        else:
            print("  还没有角色卡，将根据正史本传生成。")
            print()
            print("  [G] 生成   [M] 多抽 3 张候选   [Q] 返回")
        print(" 按对应键执行 › ", end="", flush=True)
        key = getkey_lower()
        print()

        if key == "g":
            _generate_preview_flow(entity, config, prefs)
            return
        if key == "m":
            if not _confirm_batch(
                real, BATCH_SIZE, config, prefs, had_card=has_card
            ):
                continue
            _generate_preview_flow(entity, config, prefs, batch=BATCH_SIZE)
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


def _confirm_batch(
    real: str,
    count: int,
    config: dict,
    prefs: dict,
    *,
    had_card: bool = False,
) -> bool:
    provider_key = prefs.get("provider") or config["llm"]["provider"]
    spec = config["llm"]["providers"].get(provider_key, {})
    model = spec.get("model", "?")

    _clear()
    _header(f"多抽 {count} 张候选 · {real}")
    print()
    print(f"  模型：{provider_key} / {model}")
    print(f"  生成 {count} 张候选，每张做依据核对与独立评审。")
    if had_card:
        print("  另外评审当前已保存的角色卡 1 次（在预览和评选中显示当前卡分数）。")
        print(f"  共约 {count * 2 + 1} 次模型调用。")
    else:
        print(f"  共约 {count * 2} 次模型调用。")
    print()
    print("  [Y] 开始   [N] 返回")
    print(" 按对应键执行 › ", end="", flush=True)
    key = getkey_lower()
    print()
    return key == "y"


def _build_current_candidate(
    entity: dict, provider, card: dict
) -> CardCandidate:
    """核对并评审当前已保存的角色卡，作为评选基线。"""
    checks = verify_character(entity, card)
    review = review_character(entity, card, provider, checks)
    return CardCandidate(
        card=card, checks=checks, review=review, number=0, is_current=True
    )


def _generate_candidate(
    entity: dict,
    provider,
    number: int,
    *,
    feedback: str = "",
    previous: dict | None = None,
    prefix: str = "  ",
    model_label: str = "",
) -> CardCandidate | None:
    gen_line = f"{prefix}正在生成角色卡"
    if model_label:
        gen_line += f"（{model_label}）"
    _status(gen_line + "…")
    card = generate_character(
        entity, provider, feedback=feedback, previous=previous
    )
    if not card or not (card.get("traits") or card.get("goal")):
        _clear_line()
        return None

    _status(f"{prefix}正在核对依据…")
    checks = verify_character(entity, card)
    _status(f"{prefix}正在独立评审…")
    review = review_character(entity, card, provider, checks)
    _clear_line()
    return CardCandidate(card=card, checks=checks, review=review, number=number)


def _save_candidate(entity: dict, candidate: CardCandidate) -> bool:
    try:
        saved = save_character(entity, candidate.card)
    except OSError as e:
        print(f"  保存失败：{e}")
        _pause()
        return False
    print(f"  角色卡已保存：{_rel(saved) if saved else '（未知路径）'}")
    _pause()
    return True


def _candidate_summary(candidate: CardCandidate) -> str:
    if not candidate.review.available:
        status = "未取得意见"
        score = "—"
        notes = "提示 —"
    else:
        status = (
            f"需修改 {len(candidate.review.blocking)}"
            if candidate.review.blocking
            else "通过"
        )
        score = (
            f"{candidate.review.score} 分"
            if candidate.review.score is not None
            else "—"
        )
        notes = f"提示 {len(candidate.review.notes)}"
    evidence = f"引文 {candidate.evidence_ok}/{candidate.trait_count}"
    return _pad(status, 12) + _pad(score, 9) + _pad(notes, 8) + evidence


def _candidate_brief(candidate: CardCandidate) -> str:
    """预览页里当前卡评分的一行摘要。"""
    if not candidate.review.available:
        return "未取得评审意见"
    status = (
        "通过"
        if candidate.review.ok
        else f"需修改 {len(candidate.review.blocking)} 处"
    )
    score = (
        f"{candidate.review.score} 分"
        if candidate.review.score is not None
        else "未评分"
    )
    return (
        f"{status} · {score} · 提示 {len(candidate.review.notes)}"
        f" · 引文 {candidate.evidence_ok}/{candidate.trait_count}"
    )


def _score_close(first: CardCandidate, second: CardCandidate) -> bool:
    if not first.review.available or not second.review.available:
        return False
    a = first.review.score
    b = second.review.score
    if a is None or b is None:
        return False
    return abs(a - b) <= SCORE_CLOSE


def _candidate_ranking_flow(
    entity: dict,
    candidates: list[CardCandidate],
    *,
    baseline: CardCandidate | None = None,
    config: dict,
    prefs: dict,
) -> tuple[str, int | None]:
    """候选评选页；返回 ("view", idx) / ("saved", idx) / ("back", None)。

    baseline 是当前已保存的角色卡，参与排序但不占候选编号。
    """
    real = (entity or {}).get("name", "")
    while True:
        entries = list(candidates) + ([baseline] if baseline is not None else [])
        ranked = _rank_candidates(entries)
        best = ranked[0]

        _clear()
        _header(f"候选评选 · {real}")
        print()
        for candidate in ranked:
            if candidate.is_current:
                prefix = "  [当] " + _pad("当前卡", 7)
            else:
                key_label = (
                    str(candidate.number) if 1 <= candidate.number <= 9 else "·"
                )
                prefix = (
                    f"  [{key_label}] " + _pad(f"候选 {candidate.number}", 7)
                )
            print(prefix + _candidate_summary(candidate))
        print()
        score_text = (
            f"{best.review.score} 分"
            if best.review.available and best.review.score is not None
            else "未评审"
        )
        if best.is_current:
            print(f"  推荐：当前卡（{score_text}，保留不替换）")
        else:
            print(f"  推荐：[{best.number}] 候选 {best.number}（{score_text}）")
        if not best.review.available:
            print("  注意：推荐项未取得评审意见")
        elif best.review.blocking:
            print(f"  注意：推荐项仍有 {len(best.review.blocking)} 处硬问题")
        if len(ranked) >= 2 and _score_close(ranked[0], ranked[1]):
            print("  前两名分差不超过 5 分，建议先查看，再回预览按 [T] 盲评")
        print()
        print("  [数字] 查看   [S] 保存推荐   [Q] 返回")
        print(" 按对应键执行 › ", end="", flush=True)
        key = getkey_lower()
        print()

        if key.isdigit():
            target = int(key)
            for idx, candidate in enumerate(candidates):
                if candidate.number == target:
                    return "view", idx
            continue
        if key == "q":
            return "back", None
        if key == "s":
            if best.is_current:
                print("  推荐为当前卡，保留原卡，不写盘。")
                _pause()
                return "saved", None
            needs_confirm = (not best.review.available) or bool(best.review.blocking)
            if needs_confirm:
                reason = (
                    "未取得评审意见"
                    if not best.review.available
                    else f"仍有 {len(best.review.blocking)} 处硬问题"
                )
                print(
                    f"  推荐候选{reason}，仍要保存？[Y] 保存 / [N] 取消",
                    end="",
                    flush=True,
                )
                confirm = getkey_lower()
                print()
                if confirm != "y":
                    continue
            if _save_candidate(entity, best):
                return "saved", None
            return "back", None


def _generate_preview_flow(
    entity: dict,
    config: dict,
    prefs: dict,
    *,
    batch: int = 1,
) -> None:
    real = entity.get("name", "")
    provider_key = prefs.get("provider") or config["llm"]["provider"]
    spec = config["llm"]["providers"].get(provider_key, {})
    model = spec.get("model", "?")
    model_label = f"{provider_key} / {model}"
    old_card = load_character(entity)
    had_card = bool(old_card.get("traits") or old_card.get("goal"))
    old_label = "旧卡" if had_card else "无卡"

    try:
        provider = get_provider(config, name=provider_key)
    except Exception as e:
        print(f"  初始化模型失败：{e}")
        _pause()
        return

    baseline: CardCandidate | None = None
    if had_card:
        _status("  正在评审当前卡…")
        baseline = _build_current_candidate(entity, provider, old_card)
        _clear_line()

    candidates: list[CardCandidate] = []
    batch_failed = 0

    if batch > 1:
        for i in range(batch):
            candidate = _generate_candidate(
                entity,
                provider,
                number=len(candidates) + 1,
                prefix=f"  候选 {i + 1}/{batch}：",
            )
            if candidate is None:
                batch_failed += 1
                continue
            candidates.append(candidate)
        if not candidates:
            print("  生成失败：未找到正史本传，或模型调用 / 输出解析失败")
            if had_card:
                print("  原角色卡保持不变。")
            _pause()
            return
        ranked = _rank_candidates(candidates)
        current_idx = candidates.index(ranked[0])
    else:
        candidate = _generate_candidate(
            entity,
            provider,
            number=1,
            prefix="  ",
            model_label=model_label,
        )
        if candidate is None:
            print("  生成失败：未找到正史本传，或模型调用 / 输出解析失败")
            if had_card:
                print("  原角色卡保持不变。")
            _pause()
            return
        candidates.append(candidate)
        current_idx = 0

    while True:
        current = candidates[current_idx]
        feedback = feedback_text(current.checks, current.review)

        _clear()
        title = f"角色卡预览 · {real}（尚未保存）"
        if len(candidates) > 1 or batch > 1:
            title += f"   候选 {current.number}/{len(candidates)}"
        _header(title)
        if batch_failed:
            print()
            print(f"  注意：有 {batch_failed} 张候选生成失败，已跳过。")
        print()
        _print_card_body(current.card, current.checks)
        _print_character_review(current.review)
        if baseline is not None:
            line = "  当前已保存（旧卡）：" + _candidate_brief(baseline)
            if (
                baseline.review.available or current.review.available
            ) and baseline.rank_key()[:-1] <= current.rank_key()[:-1]:
                line += "（不差于当前候选）"
            print()
            print(line)
        print()
        print("  [S] 保存当前")
        if feedback:
            print("  [G] 按意见修改")
        print("  [R] 重新生成一张")
        can_rank = len(candidates) >= 2 or baseline is not None
        if can_rank:
            if baseline is not None:
                print("  [B] 候选评选（含当前卡）")
            else:
                print(f"  [B] 候选评选（共 {len(candidates)} 张）")
        print(f"  [T] 盲评（{old_label} vs 当前候选）")
        print("  [Q] 放弃")
        print(" 按对应键执行 › ", end="", flush=True)
        key = getkey_lower()
        print()

        if key == "s":
            _save_candidate(entity, current)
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
                second=("新卡", current.card),
            )
            continue
        if key == "b" and (len(candidates) >= 2 or baseline is not None):
            status, target = _candidate_ranking_flow(
                entity,
                candidates,
                baseline=baseline,
                config=config,
                prefs=prefs,
            )
            if status == "saved":
                return
            if status == "view" and target is not None:
                current_idx = target
            continue
        if key == "g" and feedback:
            candidate = _generate_candidate(
                entity,
                provider,
                number=len(candidates) + 1,
                feedback=feedback,
                previous=current.card,
                prefix="  ",
                model_label=model_label,
            )
            if candidate is None:
                print("  生成失败：未找到正史本传，或模型调用 / 输出解析失败")
                print("  当前候选保留。")
                _pause()
                continue
            candidates.append(candidate)
            current_idx = len(candidates) - 1
            continue
        if key == "r":
            candidate = _generate_candidate(
                entity,
                provider,
                number=len(candidates) + 1,
                prefix="  ",
                model_label=model_label,
            )
            if candidate is None:
                print("  生成失败：未找到正史本传，或模型调用 / 输出解析失败")
                print("  当前候选保留。")
                _pause()
                continue
            candidates.append(candidate)
            current_idx = len(candidates) - 1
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
