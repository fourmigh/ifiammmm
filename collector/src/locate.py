"""正史定位：给定人物实体，在二十四史中定位其列传 / 本纪。

思路（实测有效）：
    用维基文库的高级搜索组合
        intitle:宋史/卷 insource:"蘇軾，字子瞻"
    把范围锁在「某部史书的各个卷」，并精确匹配正文。

两类特殊格式：
    列传：  「姓名，字XX」
    本纪：  「姓曹，諱操，字孟德」（如《三国志·武帝纪》）
"""

from __future__ import annotations

from src import net
from src.entity import Entity
from src.extract import valid_occurrence
from src.sources import wikisource

# 朝代 → 可能收录该人物的正史（繁体书名，与维基文库一致）
BOOKS_BY_DYNASTY: dict[str, list[str]] = {
    "先秦": ["史記"],
    "秦": ["史記"],
    "汉": ["史記", "漢書", "後漢書"],
    "漢": ["史記", "漢書", "後漢書"],
    "西汉": ["史記", "漢書"],
    "西漢": ["史記", "漢書"],
    "东汉": ["後漢書", "三國志"],
    "東漢": ["後漢書", "三國志"],
    "三国": ["三國志"],
    "三國": ["三國志"],
    "晋": ["晉書"],
    "晉": ["晉書"],
    "西晋": ["晉書"],
    "西晉": ["晉書"],
    "东晋": ["晉書"],
    "東晉": ["晉書"],
    "南北朝": ["宋書", "南齊書", "梁書", "陳書", "魏書", "北齊書", "周書", "南史", "北史"],
    "隋": ["隋書", "北史"],
    "唐": ["舊唐書", "新唐書"],
    "五代": ["舊五代史", "新五代史"],
    "北宋": ["宋史"],
    "南宋": ["宋史"],
    "宋": ["宋史"],
    "辽": ["遼史"],
    "遼": ["遼史"],
    "金": ["金史"],
    "元": ["元史", "新元史"],
    "明": ["明史"],
    "清": ["清史稿"],
}


class LocateError(RuntimeError):
    pass


def zi_of(entity: Entity) -> str:
    """取人物的「字」，用于精确匹配列传开头。"""
    for typ, value in entity.aliases:
        if typ in ("字",) and value:
            return value
    return ""


def split_name(name: str) -> tuple[str, str]:
    """拆出姓与名（用于本纪的「姓X，諱Y」格式）。"""
    name = (name or "").strip()
    if len(name) < 2:
        return "", ""
    return name[0], name[1:]


def books_for(dynasty: str) -> list[str]:
    d = (dynasty or "").strip()
    if not d:
        return []
    if d in BOOKS_BY_DYNASTY:
        return BOOKS_BY_DYNASTY[d]
    # 包含匹配：「東漢」→「漢」，「北宋」→「宋」
    for key, books in BOOKS_BY_DYNASTY.items():
        if key and key in d:
            return books
    return []


def _queries(book: str, name: str, zi: str) -> list[str]:
    queries: list[str] = []
    surname, given = split_name(name)

    if zi:
        queries.append(f'intitle:{book}/卷 insource:"{name}，字{zi}"')
        queries.append(f'intitle:{book}/卷 insource:"字{zi}"')

    # 尊称：姓氏 + 公（如「曹公」）
    if surname:
        queries.append(f'intitle:{book}/卷 insource:"{surname}公"')

    # 本纪格式（仅在无「字」时尝试）
    if not zi and given:
        queries.append(f'intitle:{book}/卷 insource:"姓{surname}，諱{given}"')
        queries.append(f'intitle:{book}/卷 insource:"諱{given}"')

    queries.append(f'intitle:{book}/卷 insource:"{name}"')

    # 去重
    seen: set[str] = set()
    unique: list[str] = []
    for q in queries:
        if q not in seen:
            seen.add(q)
            unique.append(q)
    return unique


def _is_volume(book: str, title: str) -> bool:
    # 只要主版本，排除四库全书本等
    return title.startswith(book + "/卷")


def find_candidates(entity: Entity, *, limit: int = 5) -> list[dict]:
    """返回可能包含该人物记载的卷，强匹配（字/讳）排前。"""
    name = entity.name
    zi = zi_of(entity)
    books = books_for(entity.effective_dynasty())
    if not books:
        return []

    seen: set[str] = set()
    results: list[dict] = []
    failures: list[Exception] = []
    attempts = 0

    for book in books:
        for query in _queries(book, name, zi):
            attempts += 1
            try:
                hits = wikisource.search(query, limit=limit)
            except (net.Cancelled, net.Skipped):
                raise
            except Exception as e:
                # 不要把网络故障伪装成「史书里没有这个人」
                failures.append(e)
                continue
            strong = ("字" in query) or ("諱" in query)
            added = False
            for hit in hits:
                title = hit.get("title", "")
                if not _is_volume(book, title) or title in seen:
                    continue
                seen.add(title)
                results.append(
                    {
                        "book": book,
                        "title": title,
                        "query": query,
                        "strong": strong,
                    }
                )
                added = True
            # 不再早停：同书其他卷可能也有旁及

    if not results and failures and len(failures) >= attempts:
        raise LocateError(f"检索失败：{failures[-1]}")

    results.sort(key=lambda r: (not r["strong"], r["title"]))
    return results


def classify(entity: Entity, text: str) -> str | None:
    """判断某卷与人物是什么关系：biography（本传/本纪）/ mention（旁及）。"""
    if not text:
        return None

    name = entity.name
    zi = zi_of(entity)

    if zi and (f"{name}，字{zi}" in text or f"{name}字{zi}" in text):
        return "biography"

    surname, given = split_name(name)
    if given and (
        f"姓{surname}，諱{given}" in text or f"姓{surname}諱{given}" in text
    ):
        return "biography"

    if valid_occurrence(text, name):
        return "mention"
    return None


def verify(entity: Entity, title: str) -> bool:
    """取文检查是否真的包含该人物。"""
    _, text = wikisource.page_text(title)
    return classify(entity, text) is not None


def epithets_of(entity: Entity) -> list[str]:
    """姓名之外的可能代称：字、姓+公、庙号、谥号。"""
    name = entity.name
    surname, _ = split_name(name)
    out = [name]

    zi = zi_of(entity)
    if zi:
        out.append(zi)

    if surname:
        out.append(f"{surname}公")

    for typ, value in entity.aliases:
        if typ in ("廟號", "諡號", "庙号", "谥号") and value and value not in out:
            out.append(value)

    return out


def classify_deep(entity: Entity, text: str, epithets: list[str]) -> str | None:
    """本传优先，其次任一有效代称出现即为旁及。"""
    if not text:
        return None

    name = entity.name
    zi = zi_of(entity)

    if zi and (f"{name}，字{zi}" in text or f"{name}字{zi}" in text):
        return "biography"

    surname, given = split_name(name)
    if given and (f"姓{surname}，諱{given}" in text or f"姓{surname}諱{given}" in text):
        return "biography"

    for epithet in epithets:
        if valid_occurrence(text, epithet):
            return "mention"
    return None


def deep_scan(entity: Entity, book: str, *, limit: int = 200) -> list[dict]:
    """整卷遍历：优先读本地缓存，缺失的卷才联网。"""
    from src import corpus

    titles = [t for t in wikisource.volumes_of(book) if _is_volume(book, t)]
    if not titles:
        return []

    pages: dict[str, str] = {}
    missing: list[str] = []
    for title in titles:
        text = corpus.load_page(title)
        if text is not None:
            pages[title] = text
        else:
            missing.append(title)

    if missing:
        fetched = wikisource.fetch_pages(missing)
        for title, text in fetched.items():
            try:
                corpus.save_page(title, text)
            except ValueError:
                pass
            pages[title] = text

    epithets = epithets_of(entity)
    results: list[dict] = []
    for title, text in pages.items():
        if not text:
            continue
        role = classify_deep(entity, text, epithets)
        if not role:
            continue
        results.append(
            {
                "book": book,
                "title": title,
                "role": role,
                "chars": len(text),
                "strong": role == "biography",
            }
        )
        if len(results) >= limit:
            break

    results.sort(key=lambda r: (r["role"] != "biography", r["title"]))
    return results


def locate(entity: Entity) -> list[dict]:
    """定位并分类，返回本传在前、旁及在后的卷列表。"""
    candidates = find_candidates(entity)
    confirmed: list[dict] = []
    for item in candidates:
        try:
            _, text = wikisource.page_text(item["title"])
        except (net.Cancelled, net.Skipped):
            raise
        except Exception:
            continue
        role = classify(entity, text)
        if not role:
            continue
        item["role"] = role
        item["chars"] = len(text)
        confirmed.append(item)

    confirmed.sort(key=lambda r: (r["role"] != "biography", r["title"]))
    return confirmed
