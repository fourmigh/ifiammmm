"""收集流程向导：姓名 → 候选（同名消歧）→ 实体确认。

M1 范围：到实体确认为止；正史/作品/野史收集在 M3–M5。
"""

from __future__ import annotations

import re
import time

from src import corpus, extract, index, locate, net
from src.config import CANDIDATES_PER_PAGE
from src.db import Store
from src.entity import Entity
from src.export import (
    add_entries,
    load_entity,
    load_manifest,
    person_dir,
    save_entity,
    save_mentions,
    save_notes,
    save_official,
    save_unofficial,
    save_work,
)
from src.sources import cbdb, daizhige, unofficial, wikidata, wikisource, works
from src.ui import console as ui
from src.ui.keys import getkey_lower

try:
    from zhconv import convert as _zh
except ImportError:
    _zh = None


def _norm(text: str) -> str:
    if _zh is None or not text:
        return text
    return _zh(text, "zh-cn")


def collect_flow(store: Store) -> None:
    ui.clear()
    ui.header("收集人物资料", "M1：姓名检索 → 同名消歧 → 实体确认")
    print()

    _ensure_corpus()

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

    entity = _choose_candidate(candidates, store, name)
    if entity is None:
        return

    _confirm_entity(entity)


def auto_collect(name: str, store: Store) -> bool:
    """自动收集：单候选全自动，多候选手动选，然后收集 + 导出。"""
    _ensure_corpus()

    print()
    ui.info(f"正在查询 CBDB：{name} …")
    try:
        candidates = cbdb.search(name, store)
    except cbdb.CbdbError as e:
        ui.error(str(e))
        return False
    except Exception as e:
        ui.error(f"CBDB 查询失败：{e}")
        return False

    if not candidates:
        ui.warn(f"CBDB 未收录「{name}」。")
        return False

    entities = _load_all(candidates, store)
    if not entities:
        ui.error("候选详情全部读取失败，请检查网络后重试。")
        return False

    entities.sort(
        key=lambda e: (
            _name_rank(e.name, name),
            -e.sort_score(),
            e.year_number(),
            e.person_id,
        )
    )

    exact = [e for e in entities if _norm(e.name) == _norm(name)]
    if len(exact) == 1:
        entity = exact[0]
        ui.info(
            f"自动选定：{entity.name}（{entity.effective_dynasty()}，"
            f"{entity.birth_death()}）"
        )
    elif len(entities) == 1:
        entity = entities[0]
        ui.info(
            f"自动选定：{entity.name}（{entity.effective_dynasty()}，"
            f"{entity.birth_death()}）"
        )
    else:
        entity = _pick_entity(entities, name)
        if entity is None:
            return False

    path = save_entity(entity)
    ui.ok(f"已保存实体档案：{path}")
    existing = _collected_types(entity)
    _collect_official(entity, skip="official" in existing)
    _collect_works(entity, skip="work" in existing)
    _collect_unofficial(entity, skip="unofficial" in existing)

    from src import rag

    try:
        result = rag.export_person(entity.name, variant="both")
        ui.ok(f"已导出：{result['chunks']} 块（简繁各一份）")
    except Exception as e:
        ui.error(f"导出失败：{e}")
        return False

    return True


def _pick_entity(entities: list[Entity], query_name: str) -> Entity | None:
    """多候选时显示列表，按数字选（与 _choose_candidate 的交互一致）。"""
    total_pages = (len(entities) + CANDIDATES_PER_PAGE - 1) // CANDIDATES_PER_PAGE
    page = 0

    while True:
        chunk = entities[
            page * CANDIDATES_PER_PAGE : (page + 1) * CANDIDATES_PER_PAGE
        ]

        ui.clear()
        ui.header(
            "同名候选",
            f"共 {len(entities)} 个候选　第 {page + 1}/{total_pages} 页",
        )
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


# ------------------------------------------------------------------ 候选列表


def _ensure_corpus() -> None:
    """收集前自动确保语料已同步、索引可用。已就绪时只做增量索引。"""
    dz = daizhige.stats()
    if not dz["synced"]:
        ui.info("首次收集需要同步语料库，可能需要几分钟 …")
        try:
            daizhige.sync(
                on_line=lambda line: print("  " + ui.truncate(line, ui.term_width() - 4))
            )
        except Exception as e:
            ui.warn(f"语料同步失败：{e}")
            ui.info("这次只能收集正史；野史和作品需要语料库")
            return
        print()
        ui.ok(f"语料就绪：{daizhige.stats()['files']} 文件")

    try:
        idx = index.stats()
        last = idx.get("last_index_at", "")
        if last:
            try:
                ts = time.mktime(time.strptime(last, "%Y-%m-%d %H:%M:%S"))
                if time.time() - ts < 600:  # 10 分钟内检查过，跳过
                    return
            except (ValueError, OverflowError):
                pass

        result = index.build(incremental=True)
    except Exception as e:
        ui.warn(f"索引更新失败：{e}")
        return

    if result["added"] or result["updated"] or result["removed"]:
        ui.ok(
            f"索引已更新：新增 {result['added']}　更新 {result['updated']}"
            f"　删除 {result['removed']}"
        )


def _choose_candidate(
    candidates: list[tuple[str, int]], store: Store, query_name: str
) -> Entity | None:
    ui.clear()
    ui.header("同名候选", "正在读取每位候选的档案")
    print()

    entities = _load_all(candidates, store)
    if not entities:
        print()
        ui.error("候选详情全部读取失败，请检查网络后重试。")
        ui.pause()
        return None

    # 姓名精确匹配优先，其次按信息完整度
    entities.sort(
        key=lambda e: (
            _name_rank(e.name, query_name),
            -e.sort_score(),
            e.year_number(),
            e.person_id,
        )
    )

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
            ent = cbdb.load_entity(pid, store)
        except cbdb.CbdbError:
            continue
        saved = load_entity(ent.name)
        if saved and saved.person_id == ent.person_id:
            ent = _merge_saved_aliases(ent, saved)
        out.append(ent)
    return out


def _merge_saved_aliases(current: Entity, saved: Entity) -> Entity:
    """把本地档案里补充的别名合并回来，避免重复查询 Wikidata。"""
    known = set(current.aliases)
    for pair in saved.aliases:
        if pair[1] and pair not in known:
            current.aliases.append(pair)
            known.add(pair)
    return current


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


def _name_rank(name: str, query: str) -> int:
    """0=完全一致，1=互相包含，2=不相关（用于候选排序）。"""
    if not query:
        return 2
    if name == query:
        return 0
    if query in name or name in query:
        return 1
    return 2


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
        ui.info("保存后将自动收集正史、作品与野史。")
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
        existing = _collected_types(entity)
        _collect_official(entity, skip="official" in existing)
        _collect_works(entity, skip="work" in existing)
        _collect_unofficial(entity, skip="unofficial" in existing)
        ui.pause()
        return


def _edit_aliases(entity: Entity) -> None:
    print()
    current = "、".join(entity.alias_names) or "（无）"
    ui.info(f"当前别名：{current}")
    ui.info("格式示例：字:孟德；不带类型时记为「其他」")
    raw = ui.ask("追加别名（顿号或逗号分隔，回车跳过）")
    if not raw:
        return
    for token in raw.replace("，", "、").replace(",", "、").split("、"):
        token = token.strip()
        if not token:
            continue
        typ, value = "其他", token
        for sep in ("：", ":"):
            if sep in token:
                head, tail = token.split(sep, 1)
                typ, value = head.strip() or "其他", tail.strip()
                break
        if value and value not in entity.alias_names:
            entity.aliases.append((typ, value))
    ui.ok(f"别名已更新：{'、'.join(entity.alias_names)}")


# ------------------------------------------------------------------ 正史收集


def _collected_types(entity: Entity) -> set[str]:
    """返回已完成且文件齐全的来源类型；缺文件则视为未完成，下次重收。"""
    data = load_manifest(entity)
    person = person_dir(entity.name)

    grouped: dict[str, list[dict]] = {}
    for entry in data.get("entries", []):
        grouped.setdefault(entry.get("type"), []).append(entry)

    completed: set[str] = set()
    for stage, entries in grouped.items():
        if not entries:
            continue
        if all((person / str(e.get("path", ""))).exists() for e in entries):
            completed.add(stage)
    return completed


def _collect_unofficial(entity: Entity, *, skip: bool = False) -> None:
    """从野史笔记中检索本人记载，按书落盘到 02_野史/。"""
    print()
    if skip:
        ui.info("野史已收集，跳过")
        return

    ui.info("正在检索野史 …")

    if not index_stats_exists():
        ui.info("全文索引未建立，跳过野史（可在「语料库维护」里同步）")
        return

    try:
        grouped = unofficial.collect(entity)
    except Exception as e:
        ui.error(f"野史检索失败：{e}")
        return

    if not grouped:
        ui.info("未在野史中找到记载")
        return

    entries: list[dict] = []
    for book, snippets in grouped.items():
        path = save_unofficial(entity, book, snippets)
        try:
            rel = str(path.relative_to(person_dir(entity.name)))
        except ValueError:
            rel = str(path)

        entries.append(
            {
                "id": f"unofficial:{book}",
                "type": "unofficial",
                "source": "daizhige",
                "book": book,
                "path": rel,
                "chars": sum(len(s) for s in snippets),
                "role": "unofficial",
                "snippets": len(snippets),
            }
        )
        ui.ok(f"{book} → {len(snippets)} 处")

    if entries:
        add_entries(entity, entries)
        ui.ok(f"野史已写入 manifest（{len(entries)} 部）")


def index_stats_exists() -> bool:
    from src import index

    return bool(index.stats().get("exists"))


def _collect_works(entity: Entity, *, skip: bool = False) -> None:
    """在四库别集中查找本人文集并复制到 03_作品/。"""
    print()
    if skip:
        ui.info("作品已收集，跳过")
        return

    ui.info("正在查找作品 …")
    try:
        found = works.find_works(entity)
    except Exception as e:
        ui.error(f"作品查找失败：{e}")
        return

    if not found:
        ui.info("未在四库别集中找到对应文集")
        return

    entries: list[dict] = []
    for item in found[:8]:
        try:
            path = save_work(
                entity, item["path"], item["title"], part=item.get("part")
            )
            chars = len(path.read_text(encoding="utf-8", errors="ignore"))
        except OSError as e:
            ui.error(f"{item['title']} 复制失败：{e}")
            continue

        try:
            rel = str(path.relative_to(person_dir(entity.name)))
        except ValueError:
            rel = str(path)

        entries.append(
            {
                "id": f"work:{item['title']}",
                "type": "work",
                "source": "daizhige",
                "book": item["title"],
                "path": rel,
                "chars": chars,
                "role": "work",
            }
        )
        ui.ok(f"{item['title']} → {chars} 字")

    if entries:
        add_entries(entity, entries)
        ui.ok(f"作品已写入 manifest（{len(entries)} 部）")


def _collect_official(entity: Entity, *, skip: bool = False) -> None:
    """按实体定位正史列传，取文、切传、落盘。"""
    print()
    if skip:
        ui.info("正史已收集，跳过")
        _collect_notes(entity)
        return

    if not locate.zi_of(entity):
        ui.info("CBDB 无「字」记录，正在从 Wikidata 补充 …")
        try:
            person = wikidata.find_person(entity.name, entity.birth, entity.death)
        except Exception as e:
            person = None
            ui.info(f"Wikidata 查询失败：{e}")

        if person and person["courtesy_names"]:
            for zi in person["courtesy_names"]:
                if zi and zi not in entity.alias_names:
                    entity.aliases.append(("字", zi))
            save_entity(entity)
            ui.ok(f"补充字：{'、'.join(person['courtesy_names'])}　（{person['qid']}）")
        else:
            ui.info("Wikidata 未找到可用的「字」")

    ui.info("正在定位正史列传 …")
    try:
        results = locate.locate(entity)
    except net.Cancelled:
        raise
    except Exception as e:
        ui.error(f"定位失败：{e}")
        return

    biographies = [r for r in results if r.get("role") == "biography"]
    mentions = [r for r in results if r.get("role") == "mention"]

    # 对本传所在的书做整卷扫描，补齐其他卷里的旁及
    if biographies:
        for book in sorted({b["book"] for b in biographies}):
            ui.info(f"整卷扫描《{book}》…")
            try:
                deep = locate.deep_scan(entity, book)
            except net.Cancelled:
                raise
            except Exception as e:
                ui.info(f"《{book}》扫描失败：{e}")
                continue
            known = {m["title"] for m in mentions} | {
                b["title"] for b in biographies
            }
            added = 0
            for item in deep:
                if item["title"] in known:
                    continue
                if item["role"] == "mention":
                    mentions.append(item)
                    known.add(item["title"])
                    added += 1
            if added:
                ui.ok(f"《{book}》新增 {added} 处旁及")

    entries: list[dict] = []
    if not biographies:
        ui.warn("未在正史中找到本传。")

    for item in biographies:
        title = item["title"]
        text = corpus.load_page(title)
        if text is None:
            ui.info(f"获取 {title} …")
            try:
                _, text = wikisource.page_text(title)
            except net.Cancelled:
                raise
            except Exception as e:
                ui.error(f"{title} 获取失败：{e}")
                continue
            corpus.save_page(title, text)

        biography = extract.extract_biography(text, entity)
        if not biography.strip():
            ui.warn(f"{title} 未能切出列传")
            continue

        path = save_official(entity, title, biography)
        try:
            rel = str(path.relative_to(person_dir(entity.name)))
        except ValueError:
            rel = str(path)

        book, _, chapter = title.partition("/")
        entries.append(
            {
                "id": f"official:{title}",
                "type": "official",
                "source": "wikisource",
                "book": book,
                "chapter": chapter,
                "title": title,
                "path": rel,
                "chars": len(biography),
                "role": "biography",
            }
        )
        ui.ok(f"{title} → {len(biography)} 字　{path.name}")

    if mentions:
        entries.extend(_collect_mentions(entity, mentions))

    if entries:
        add_entries(entity, entries)
        ui.ok(f"已写入 manifest（{len(entries)} 条）")
        ui.info(f"输出目录：{person_dir(entity.name)}")

    _collect_notes(entity)


def _collect_notes(entity: Entity) -> None:
    """从殆知阁正史提取注文（如裴注），补到 01_正史/注/。"""
    from src.sources import notes as notes_src

    person = person_dir(entity.name)
    notes_dir = person / "01_正史" / "注"
    if notes_dir.exists() and any(notes_dir.glob("*.txt")):
        ui.info("注文已收集，跳过")
        return

    try:
        found = notes_src.collect(entity)
    except Exception as e:
        ui.error(f"注文收集失败：{e}")
        return

    if not found:
        return

    entries: list[dict] = []
    for book, items in found.items():
        path = save_notes(entity, book, items)
        try:
            rel = str(path.relative_to(person))
        except ValueError:
            rel = str(path)

        entries.append(
            {
                "id": f"note:{book}",
                "type": "note",
                "source": "daizhige",
                "book": book,
                "path": rel,
                "chars": sum(len(s) for s in items),
                "role": "note",
                "notes": len(items),
            }
        )
        ui.ok(f"{book} 注文 {len(items)} 条")

    if entries:
        add_entries(entity, entries)
        ui.ok(f"注文已写入 manifest（{len(entries)} 部）")


def _collect_mentions(entity: Entity, mentions: list[dict]) -> list[dict]:
    """把旁及记载按书合并另存，最多处理 40 卷。"""
    epithets = locate.epithets_of(entity)
    grouped: dict[str, list[dict]] = {}

    for item in mentions[:40]:
        title = item["title"]
        book, _, chapter = title.partition("/")
        text = corpus.load_page(title)
        if text is None:
            ui.info(f"获取 {title} …")
            try:
                _, text = wikisource.page_text(title)
            except net.Cancelled:
                raise
            except Exception as e:
                ui.error(f"{title} 获取失败：{e}")
                continue
            corpus.save_page(title, text)

        snippets = extract.extract_mentions(text, entity, names=epithets)
        if not snippets:
            continue

        grouped.setdefault(book or "未知", []).append(
            {"chapter": chapter or "全", "snippets": snippets}
        )

    entries: list[dict] = []
    for book, items in grouped.items():
        path = save_mentions(entity, book, items)
        try:
            rel = str(path.relative_to(person_dir(entity.name)))
        except ValueError:
            rel = str(path)

        total_chars = sum(sum(len(s) for s in it["snippets"]) for it in items)
        total_snippets = sum(len(it["snippets"]) for it in items)

        entries.append(
            {
                "id": f"mention:{book}",
                "type": "official",
                "source": "wikisource",
                "book": book,
                "path": rel,
                "chapters": [it["chapter"] for it in items],
                "chars": total_chars,
                "role": "mention",
                "snippets": total_snippets,
            }
        )
        ui.ok(f"{book} → {len(items)} 卷 / {total_snippets} 处旁及")

    return entries
