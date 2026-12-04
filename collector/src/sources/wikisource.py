"""维基文库（zh.wikisource.org）客户端。

- 免费、无需登录、MediaWiki API
- 收录二十四史（按卷）、先秦典籍、诗文别集
- 内容许可 CC BY-SA，引用需署名
- 网络可达性依赖国际网络（可能需要 VPN），由 src.net 统一处理
"""

from __future__ import annotations

import json
import urllib.parse

from src import net

API = "https://zh.wikisource.org/w/api.php"
LABEL = "维基文库"


class WikisourceError(RuntimeError):
    pass


def _api(params: dict, *, timeout: int = 20) -> dict:
    query = {"format": "json", "formatversion": "2", **params}
    url = API + "?" + urllib.parse.urlencode(query)
    raw = net.fetch(url, label=LABEL, timeout=timeout)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise WikisourceError(f"维基文库返回了非 JSON 内容：{raw[:80]}") from e
    if "error" in data:
        raise WikisourceError(str(data["error"]))
    return data


def search(keyword: str, limit: int = 10) -> list[dict]:
    """全文搜索，返回 [{title, snippet, ...}]。"""
    data = _api(
        {
            "action": "query",
            "list": "search",
            "srsearch": keyword,
            "srlimit": str(limit),
        }
    )
    return data.get("query", {}).get("search", [])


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
