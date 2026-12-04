"""CTEXT（中国哲学书电子化计划）客户端。

认证说明（实测 2026-12）：
- 没有自助申请 API key 的入口；官方 apikey 参数需邮件联系站长特批
- 网页认证靠「登录 CTP 帐户」的 cookie
- 官方 Python 库（pip install ctext）只支持 setapikey()，不提供登录函数

本模块的登录实现要点：
1. 先 GET 登录页建立会话，再 POST 登录
2. 使用浏览器 UA，并带上 Referer / Origin（ctext 是 CORS 设计）
3. 登录后先在 ctext.org 上确认母站已登录，再检查 api.ctext.org
4. 请求 api.ctext.org 时手动附加 Cookie 头，绕过 host-only cookie
   不跨子域的浏览器行为限制
"""

from __future__ import annotations

import http.cookiejar
import json
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from src.config import DATA_DIR

CTEXT_API = "https://api.ctext.org"
CTEXT_LOGIN = "https://ctext.org/account.pl"
CTEXT_LOGIN_PAGE = "https://ctext.org/account.pl?if=en"
CTEXT_SITE = "https://ctext.org"
COOKIE_FILE = DATA_DIR / "ctext_cookies.json"
TIMEOUT = 25

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


class CtextError(RuntimeError):
    pass


class CtextAuthError(CtextError):
    """未登录 / 登录态失效。"""


# ------------------------------------------------------------------ Cookie 持久化


def _dump_cookies(jar: http.cookiejar.CookieJar) -> list[dict]:
    return [
        {
            "name": c.name,
            "value": c.value,
            "domain": c.domain,
            "path": c.path,
            "secure": c.secure,
            "expires": c.expires,
        }
        for c in jar
    ]


def _load_jar(rows: list[dict]) -> http.cookiejar.CookieJar:
    jar = http.cookiejar.CookieJar()
    for row in rows:
        domain = row.get("domain") or "ctext.org"
        jar.set_cookie(
            http.cookiejar.Cookie(
                version=0,
                name=row["name"],
                value=row["value"],
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=True,
                domain_initial_dot=domain.startswith("."),
                path=row.get("path") or "/",
                path_specified=True,
                secure=bool(row.get("secure")),
                expires=row.get("expires"),
                discard=False,
                comment=None,
                comment_url=None,
                rest={},
                rfc2109=False,
            )
        )
    return jar


def save_cookies(jar: http.cookiejar.CookieJar) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    COOKIE_FILE.write_text(
        json.dumps(_dump_cookies(jar), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def cookies_exist() -> bool:
    return COOKIE_FILE.exists()


def clear_cookies() -> None:
    COOKIE_FILE.unlink(missing_ok=True)


def cookie_names(jar: http.cookiejar.CookieJar) -> list[str]:
    return [f"{c.name}@{c.domain}" for c in jar]


# ------------------------------------------------------------------ 会话


class CtextSession:
    def __init__(self, jar: http.cookiejar.CookieJar) -> None:
        self.jar = jar
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar)
        )

    # ---- 请求底层 ----
    def _cookie_header(self) -> str:
        """把所有 ctext.org 域的 cookie 拼成请求头，跨子域也能带上。"""
        parts = []
        for cookie in self.jar:
            if cookie.domain.endswith("ctext.org"):
                parts.append(f"{cookie.name}={cookie.value}")
        return "; ".join(parts)

    def _request(self, url: str, data: bytes | None = None, referer: str | None = None) -> str:
        headers = {
            "User-Agent": BROWSER_UA,
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh-TW;q=0.8,en;q=0.5",
        }
        if referer:
            headers["Referer"] = referer

        is_api = url.startswith(CTEXT_API)
        try:
            if is_api:
                # API 子域：手动带 cookie，不依赖 cookiejar 的域匹配
                headers["Origin"] = CTEXT_SITE
                cookie = self._cookie_header()
                if cookie:
                    headers["Cookie"] = cookie
                req = urllib.request.Request(url, data=data, headers=headers)
                with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                    return resp.read().decode("utf-8", errors="replace")

            # 母站：走 opener，由 cookiejar 维护会话
            req = urllib.request.Request(url, data=data, headers=headers)
            with self.opener.open(req, timeout=TIMEOUT) as resp:
                return resp.read().decode("utf-8", errors="replace")

        except urllib.error.HTTPError as e:
            raise CtextError(f"CTEXT 返回 HTTP {e.code}（{url}）") from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise CtextError(f"CTEXT 网络请求失败：{e}") from e

    def _call(self, function: str, **params) -> str:
        query = urllib.parse.urlencode(params)
        url = f"{CTEXT_API}/{function}"
        if query:
            url += "?" + query
        return self._request(url, referer=CTEXT_SITE + "/tools/api")

    def _call_json(self, function: str, **params):
        raw = self._call(function, **params)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as e:
            raise CtextError(f"CTEXT {function} 返回了非 JSON 内容") from e

    # ---- 母站登录判断 ----
    def site_logged_in(self) -> bool:
        """ctext.org 本身是否已登录：已登录时账号页不再出现密码输入框。"""
        html = self._request(CTEXT_LOGIN_PAGE, referer=CTEXT_SITE)
        return 'name="pw"' not in html

    # ---- 业务接口 ----
    def status(self) -> dict:
        data = self._call_json("getstatus")
        if isinstance(data, dict) and "error" in data:
            raise CtextError(str(data["error"]))
        return data

    def is_logged_in(self) -> bool:
        try:
            return str(self.status().get("loggedin", "")).lower() == "true"
        except CtextError:
            return False

    def titles(self) -> list[dict]:
        data = self._call_json("gettexttitles")
        if isinstance(data, dict) and "error" in data:
            raise CtextError(str(data["error"]))
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            for key in ("books", "titles", "texts", "items"):
                if isinstance(data.get(key), list):
                    return data[key]
        return []

    def search_title(self, keyword: str) -> list[dict]:
        data = self._call_json("searchtexts", title=keyword)
        if isinstance(data, dict) and "error" in data:
            raise CtextError(str(data["error"]))
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            for key in ("books", "texts", "items", "results"):
                if isinstance(data.get(key), list):
                    return data[key]
        return []

    def text_info(self, urn: str) -> dict:
        return self._call_json("gettextinfo", urn=urn)

    def text(self, urn: str) -> tuple[str, list[str]]:
        """取一部典籍或一章的正文，返回 (标题, 段落列表)。"""
        raw = self._call("gettext", urn=urn).strip()

        if raw.startswith("{"):
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                data = None
            if isinstance(data, dict) and "error" in data:
                err = data["error"]
                if isinstance(err, dict):
                    code = str(err.get("code", ""))
                    desc = str(err.get("description", ""))
                else:
                    code, desc = "", str(err)
                if code == "ERR_REQUIRES_AUTHENTICATION":
                    raise CtextAuthError(f"{code}: {desc}")
                raise CtextError(f"{code}: {desc}".strip(": "))

        try:
            root = ET.fromstring(raw)
        except ET.ParseError as e:
            raise CtextError(f"CTEXT 返回了无法解析的内容：{raw[:120]}") from e

        title = (root.findtext("title") or "").strip()
        paragraphs = [
            "".join(p.itertext()).strip()
            for p in root.iter("para")
            if "".join(p.itertext()).strip()
        ]
        if not paragraphs:
            body = (root.findtext("fulltext") or "").strip()
            if body:
                paragraphs = [line.strip() for line in body.splitlines() if line.strip()]
        return title, paragraphs


def login(username: str, password: str) -> CtextSession:
    """用账号密码登录。密码不落盘，只保存登录后的 cookie。"""
    jar = http.cookiejar.CookieJar()
    session = CtextSession(jar)

    # 1. 先建立会话
    session._request(CTEXT_LOGIN_PAGE, referer=CTEXT_SITE)

    # 2. 提交登录
    payload = urllib.parse.urlencode(
        {"if": "en", "un": username, "pw": password, "nologout": "on", "redirect": ""}
    ).encode("utf-8")
    session._request(CTEXT_LOGIN, payload, referer=CTEXT_LOGIN_PAGE)

    # 3. 先在母站确认
    if not session.site_logged_in():
        raise CtextAuthError(
            "账号或密码未被接受：ctext.org 上仍显示登录表单。"
            "请确认用户名（不是邮箱时改用用户名）与密码，或该站点是否要求人工验证。"
        )

    # 4. 再确认 API 是否识别登录态
    try:
        status = session.status()
    except CtextError as e:
        save_cookies(jar)
        raise CtextAuthError(f"母站已登录，但查询 API 状态失败：{e}") from e

    if str(status.get("loggedin", "")).lower() != "true":
        save_cookies(jar)
        raise CtextAuthError(
            "母站已登录，但 api.ctext.org 未识别登录态。"
            "可能是 API 子域不共享登录 cookie，或 API 对 Origin/UA 有额外校验。"
            "cookie 已保存，便于继续排查。"
        )

    save_cookies(jar)
    return session


def load_session() -> CtextSession | None:
    if not COOKIE_FILE.exists():
        return None
    try:
        rows = json.loads(COOKIE_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    if not isinstance(rows, list) or not rows:
        return None
    return CtextSession(_load_jar(rows))


# ------------------------------------------------------------------ 诊断


def diagnose_login(username: str, password: str) -> dict:
    """逐步执行登录并收集诊断信息，不抛异常。用于排查登录失败。"""
    jar = http.cookiejar.CookieJar()
    session = CtextSession(jar)
    details: dict = {
        "steps": [],
        "cookies": [],
        "site_logged_in": False,
        "api_status": None,
        "api_cookie_sent": "",
        "error": None,
    }

    try:
        session._request(CTEXT_LOGIN_PAGE, referer=CTEXT_SITE)
        details["steps"].append("GET 登录页：成功")
    except CtextError as e:
        details["error"] = f"GET 登录页失败：{e}"
        return details

    try:
        payload = urllib.parse.urlencode(
            {"if": "en", "un": username, "pw": password, "nologout": "on", "redirect": ""}
        ).encode("utf-8")
        session._request(CTEXT_LOGIN, payload, referer=CTEXT_LOGIN_PAGE)
        details["steps"].append("POST 登录：已提交")
    except CtextError as e:
        details["error"] = f"POST 登录失败：{e}"
        details["cookies"] = cookie_names(jar)
        return details

    details["cookies"] = cookie_names(jar)
    details["steps"].append(f"登录后 cookie：{details['cookies'] or '（无）'}")

    details["site_logged_in"] = session.site_logged_in()
    details["steps"].append(
        "ctext.org 母站登录态：" + ("已登录" if details["site_logged_in"] else "未登录")
    )

    details["api_cookie_sent"] = session._cookie_header()
    try:
        details["api_status"] = session.status()
        details["steps"].append(f"api.ctext.org getstatus：{details['api_status']}")
    except CtextError as e:
        details["error"] = f"API status 失败：{e}"

    if details["site_logged_in"]:
        save_cookies(jar)

    return details
