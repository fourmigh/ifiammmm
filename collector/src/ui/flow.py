"""收集流程向导：姓名 → 候选（同名消歧）→ 实体确认。

M1 范围：到实体确认为止；正史/作品/野史收集在 M3–M5。
"""

from __future__ import annotations

import re

from src.config import CANDIDATES_PER_PAGE
from src.db import Store
from src.entity import Entity
from src.export import save_entity
from src.sources import cbdb
from src.ui import console as ui
from src.ui.keys import getkey_lower


def collect_flow(store: Store) -> None:
    ui.clear()
    ui.header("收集人物资料", "M1：姓名检索 → 同名消歧 → 实体确认")
    print()

    name = ui.ask("请输入人物姓名（Q 取消）")
    if not name or name.lower() in ("q", "quit", "exit"):
        return

    print()
    ui.info(f"正在查询 CBDB：{name} …")
    try:
        candidates = cbdb.search(name, store)
    except cbdb.CbdbError as e:
        print()
        ui.error(str(e))
        ui.pause()
        return

    if not candidates:
        print()
        ui.warn(f"CBDB 未收录「{name}」。")
        ui.info("CBDB 主要覆盖唐至清，先秦秦汉人物常常查不到。")
        ui.info("下一步（M2）会在这里接入离线全文库作为降级路径。")
        ui.pause()
        return

    entity = _choose_candidate(candidates, store)
    if entity is None:
        return

    _confirm_entity(entity)


# ------------------------------------------------------------------ 候选列表


def _choose_candidate(candidates: list[tuple[str, int]], store: Store) -> Entity | None:
    ui.clear()
    ui.header("同名候选", "正在读取每位候选的档案")
    print()

    entities = _load_all(candidates, store)
    if not entities:
        print()
        ui.error("候选详情全部读取失败，请检查网络后重试。")
        ui.pause()
        return None

    # 信息越完整、年代越早的排前面，让重要人物浮到第一页
    entities.sort(key=lambda e: (-e.sort_score(), e.year_number(), e.person_id))

    total_pages = (len(entities) + CANDIDATES_PER_PAGE - 1) // CANDIDATES_PER_PAGE
    page = 0

    while True:
        chunk = entities[
            page * CANDIDATES_PER_PAGE : (page + 1) * CANDIDATES_PER_PAGE
        ]

        ui.clear()
        ui.header("同名候选", f"共 {len(entities)} 个候选　第 {page + 1}/{total_pages} 页")
        print()
        _render_candidates(chunk)
        print()

        hints = ["数字键选定", "Q 取消"]
        if total_pages > 1:
            if page > 0:
                hints.insert(0, "P 上一页")
            if page < total_pages - 1:
                hints.insert(0, "N 下一页")
        ui.footer("　".join(hints))

        print(" 按数字键选定 › ", end="", flush=True)
        key = getkey_lower()
        print()

        if key == "q":
            return None
        if key == "n" and page < total_pages - 1:
            page += 1
            continue
        if key == "p" and page > 0:
            page -= 1
            continue
        if key.isdigit():
            idx = int(key) - 1
            if 0 <= idx < len(chunk):
                return chunk[idx]


def _load_all(candidates: list[tuple[str, int]], store: Store) -> list[Entity]:
    total = len(candidates)
    cached = sum(1 for _, pid in candidates if store.get_person(pid) is not None)
    if total > 1:
        ui.info(f"共 {total} 个候选，其中 {cached} 个已缓存")
        if cached < total:
            ui.info("首次查询需逐条读取 CBDB，稍慢；之后再查会秒开")
        print()

    out: list[Entity] = []
    for i, (_, pid) in enumerate(candidates, 1):
        ui.progress(i, total, "正在读取候选详情")
        try:
            out.append(cbdb.load_entity(pid, store))
        except cbdb.CbdbError:
            continue
    return out


def _render_candidates(entities: list[Entity]) -> None:
    cols = _column_widths(ui.term_width())

    # 表头
    heads = ["姓名", "朝代", "年代", "籍贯", "科第/官职", "字号"]
    header = " ".join(ui.pad(ui.truncate(h, cols[i]), cols[i]) for i, h in enumerate(heads))
    print("     " + ui.c(header, "gray"))

    for i, ent in enumerate(entities, 1):
        marker = f"[{i}] "
        row = [
            _display_name(ent.name),
            ent.effective_dynasty(),
            ent.birth_death(),
            ent.address or "—",
            ent.short_label(),
            ent.alias_line() if ent.alias_names else "—",
        ]
        cells = " ".join(
            ui.pad(ui.truncate(cell, cols[j]), cols[j]) for j, cell in enumerate(row)
        )
        print(" " + ui.c(marker, "yellow") + cells)


def _display_name(name: str) -> str:
    """CBDB 的关联人物会带括号，如「任採蓮(蘇軾乳母)」，截出主名并加标记。"""
    clean = re.split(r"[（(]", name)[0].strip()
    if clean and clean != name:
        return clean + "※"
    return name


def _column_widths(tw: int) -> list[int]:
    """按终端宽度分配六列宽度，保证不换行。"""
    prefix, gaps = 4, 5
    avail = max(40, tw - prefix - gaps - 2)
    name, dyn, dates, addr = 10, 6, 11, 8
    rest = max(16, avail - (name + dyn + dates + addr))
    detail = int(rest * 0.52)
    alias = rest - detail
    return [name, dyn, dates, addr, detail, alias]


# ------------------------------------------------------------------ 实体确认


def _confirm_entity(entity: Entity) -> None:
    while True:
        ui.clear()
        ui.header("已确认实体", f"CBDB #{entity.person_id}")
        print()

        texts_line = " / ".join(entity.texts[:4]) + (" …" if len(entity.texts) > 4 else "")
        post_line = "；".join(entity.postings[:3]) + (" …" if len(entity.postings) > 3 else "")
        entry_line = " / ".join(entity.entries[:2]) if entity.entries else "—"
        statuses = [s for s in entity.statuses if not s.startswith("[")]
        status_line = " / ".join(statuses[:5]) if statuses else "—"

        ui.box(
            [
                f"{ui.c(entity.name, 'bold')}　CBDB #{entity.person_id}",
                f"{entity.effective_dynasty()}　"
                f"{entity.birth_death()}　{entity.address or '籍贯未详'}",
                f"别名：{entity.alias_line()}",
                f"身份：{status_line}",
                f"科第：{entry_line}",
                f"著作：{texts_line or '—'}",
                f"官职：{post_line or '—'}",
            ],
            title="实体档案",
        )

        print()
        ui.info("M1 到此为止：下一步将收集正史、作品与野史。")
        print()
        ui.footer("Enter 保存并返回　E 追加别名　Q 放弃")

        print(" › ", end="", flush=True)
        key = getkey_lower()
        print()

        if key == "q":
            return
        if key == "e":
            _edit_aliases(entity)
            continue

        path = save_entity(entity)
        print()
        ui.ok(f"已保存实体档案：{path}")
        ui.pause()
        return


def _edit_aliases(entity: Entity) -> None:
    print()
    current = "、".join(entity.alias_names) or "（无）"
    ui.info(f"当前别名：{current}")
    raw = ui.ask("追加别名（顿号或逗号分隔，回车跳过）")
    if not raw:
        return
    for token in raw.replace("，", "、").replace(",", "、").split("、"):
        token = token.strip()
        if token and token not in entity.alias_names:
            entity.aliases.append(("其他", token))
    ui.ok(f"别名已更新：{'、'.join(entity.alias_names)}")
