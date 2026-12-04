"""维基文库（zh.wikisource.org）客户端。

- 免费、无需登录、MediaWiki API
- 收录二十四史（按卷）、先秦典籍、诗文别集
- 内容许可 CC BY-SA，引用需署名
- 网络可达性依赖国际网络（可能需要 VPN），由 src.net 统一处理
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse

from src import net

API = "https://zh.wikisource.org/w/api.php"
LABEL = "维基文库"

# 维基媒体对未认证请求有频率限制，实测连续请求会 429
MIN_INTERVAL = 2.0
_last_request = 0.0
_search_cache: dict[tuple[str, int], list[dict]] = {}


class WikisourceError(RuntimeError):
    pass


def _throttle() -> None:
    global _last_request
    now = time.time()
    wait = MIN_INTERVAL - (now - _last_request)
    if wait > 0:
        time.sleep(wait)
    _last_request = time.time()


def _api(params: dict, *, timeout: int = 20, retries: int = 2) -> dict:
    query = {"format": "json", "formatversion": "2", **params}
    url = API + "?" + urllib.parse.urlencode(query)

    raw = ""
    for attempt in range(retries + 1):
        _throttle()
        try:
            raw = net.fetch(url, label=LABEL, timeout=timeout)
            break
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < retries:
                time.sleep(15 * (attempt + 1))
                continue
            raise WikisourceError("维基文库限流（HTTP 429），请稍后再试") from e

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise WikisourceError(f"维基文库返回了非 JSON 内容：{raw[:80]}") from e
    if "error" in data:
        raise WikisourceError(str(data["error"]))
    return data


def search(keyword: str, limit: int = 10) -> list[dict]:
    """全文搜索，返回 [{title, snippet, ...}]。结果在本次运行内缓存。"""
    key = (keyword, limit)
    if key in _search_cache:
        return _search_cache[key]

    data = _api(
        {
            "action": "query",
            "list": "search",
            "srsearch": keyword,
            "srlimit": str(limit),
        }
    )
    results = data.get("query", {}).get("search", [])
    _search_cache[key] = results
    return results


def page_text(title: str) -> tuple[str, str]:
    """取某页纯文本，返回 (规范标题, 正文)。页面不存在时正文为空。"""
    data = _api(
        {
            "action": "query",
            "prop": "extracts",
            "explaintext": "1",
            "titles": title,
            "redirects": "1",
        }
    )
    pages = data.get("query", {}).get("pages", [])
    if not pages:
        return title, ""
    page = pages[0]
    if page.get("missing"):
        return page.get("title", title), ""
    return page.get("title", title), (page.get("extract") or "")


def fetch_pages(titles: list[str], *, batch: int = 20) -> dict[str, str]:
    """批量取多页纯文本（每批最多 20 个），返回 {标题: 正文}。

    用 revisions 接口取 wikitext 后在本地清洗；一次请求可拿多卷，
    extract 接口的 exlimit 对完整正文不生效，所以改用这个。
    """
    result: dict[str, str] = {}
    for i in range(0, len(titles), batch):
        chunk = titles[i : i + batch]
        if not chunk:
            continue
        data = _api(
            {
                "action": "query",
                "prop": "revisions",
                "rvslots": "main",
                "rvprop": "content",
                "titles": "|".join(chunk),
                "redirects": "1",
            }
        )
        for page in data.get("query", {}).get("pages", []):
            if page.get("missing"):
                continue
            revisions = page.get("revisions") or []
            if not revisions:
                continue
            content = revisions[0].get("slots", {}).get("main", {}).get("content", "")
            if content:
                result[page.get("title", "")] = clean_wikitext(content)
    return result


_LINK_RE = re.compile(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]")
_TAG_RE = re.compile(r"<[^>]+>")
_SECTION_RE = re.compile(r"\| *section *= *([^\n|}]*)")

# 特殊字符模板 {{!|字|注}}，尽量保留「字」
_SPECIAL_RE = re.compile(r"\{\{!\|([^|}\n]*)(?:\|[^}\n]*)?\}\}")


def strip_templates(text: str) -> str:
    """按 {{ }} 配平扫描，删除所有模板（含嵌套），保留模板之外的正文。"""
    out: list[str] = []
    depth = 0
    i = 0
    n = len(text)
    while i < n:
        two = text[i : i + 2]
        if two == "{{":
            depth += 1
            i += 2
            continue
        if two == "}}" and depth > 0:
            depth -= 1
            i += 2
            continue
        if depth == 0:
            out.append(text[i])
        i += 1
    return "".join(out)


def clean_wikitext(text: str) -> str:
    """把维基文库的 wikitext 清洗成接近纯文本的内容。

    模板（header、注文、特殊字符）整体删除，只保留条目正文。
    """
    if not text:
        return ""

    text = _SPECIAL_RE.sub(r"\1", text)
    text = strip_templates(text)
    text = _LINK_RE.sub(r"\1", text)
    text = _TAG_RE.sub("", text)

    lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("|") and "=" in line:
            continue
        lines.append(line)

    return "\n".join(lines).strip()


def section_title(text: str) -> str:
    """从 wikitext 的 header 模板里取篇名，如「魏書·荀彧荀攸賈詡傳」。"""
    m = _SECTION_RE.search(text or "")
    return m.group(1).strip() if m else ""


def fetch_raw_pages(titles: list[str], *, batch: int = 20) -> dict[str, str]:
    """批量取原始 wikitext（不清洗），需要篇名时用。"""
    result: dict[str, str] = {}
    for i in range(0, len(titles), batch):
        chunk = titles[i : i + batch]
        if not chunk:
            continue
        data = _api(
            {
                "action": "query",
                "prop": "revisions",
                "rvslots": "main",
                "rvprop": "content",
                "titles": "|".join(chunk),
                "redirects": "1",
            }
        )
        for page in data.get("query", {}).get("pages", []):
            if page.get("missing"):
                continue
            revisions = page.get("revisions") or []
            if revisions:
                content = (
                    revisions[0].get("slots", {}).get("main", {}).get("content", "")
                )
                if content:
                    result[page.get("title", "")] = content
    return result


def exists(title: str) -> bool:
    _, text = page_text(title)
    return bool(text.strip())


def list_subpages(prefix: str, limit: int = 500) -> list[str]:
    """列出以 prefix 开头的页面，如《宋史/》下的各卷。"""
    data = _api(
        {
            "action": "query",
            "list": "allpages",
            "apprefix": prefix,
            "aplimit": str(limit),
        }
    )
    return [p["title"] for p in data.get("query", {}).get("allpages", [])]


def volumes_of(book: str) -> list[str]:
    """列出某书的全部卷，如 volumes_of('宋史')。"""
    return list_subpages(book + "/", limit=500)
