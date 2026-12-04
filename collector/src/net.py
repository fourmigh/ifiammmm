"""统一网络层。

设计原则：
- 不预先判断"哪个源需要 VPN"，而是**先尝试连接**
- 连不上时（交互模式）暂停，提示用户打开 VPN 后按键重试
- 同一主机重试成功后，本次运行内不再重复检测

按键：
    R 重试    S 跳过当前源    Q 取消当前操作
"""

from __future__ import annotations

import socket
import urllib.error
import urllib.parse
import urllib.request

from src.config import USER_AGENT
from src.ui import console as ui
from src.ui.keys import getkey_lower

DEFAULT_TIMEOUT = 25
PROBE_TIMEOUT = 3

_interactive = True
_available: dict[str, bool] = {}


class NetworkError(RuntimeError):
    """网络请求失败。"""


class Skipped(RuntimeError):
    """用户选择跳过当前源。"""

    def __init__(self, url: str) -> None:
        self.url = url
        self.host = _host(url)
        super().__init__(f"已跳过：{self.host}")


class Cancelled(RuntimeError):
    """用户取消了当前操作。"""


def set_interactive(flag: bool) -> None:
    global _interactive
    _interactive = flag


def is_interactive() -> bool:
    return _interactive


def _host(url: str) -> str:
    return urllib.parse.urlparse(url).netloc


def _describe(error: BaseException) -> str:
    reason = getattr(error, "reason", error)
    if isinstance(reason, (socket.timeout, TimeoutError)):
        return "连接超时"
    if isinstance(reason, socket.gaierror):
        return "域名解析失败（DNS）"
    if isinstance(reason, ConnectionResetError):
        return "连接被重置"
    if isinstance(reason, ConnectionRefusedError):
        return "连接被拒绝"
    text = str(reason).strip()
    return text[:90] if text else type(reason).__name__


def _request_once(
    url: str,
    *,
    headers: dict | None = None,
    data: bytes | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> str:
    req = urllib.request.Request(url, data=data, headers=headers or {})
    if "User-Agent" not in (headers or {}):
        req.add_header("User-Agent", USER_AGENT)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError:
        raise
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as e:
        raise NetworkError(_describe(e)) from e


def probe(url: str, *, timeout: int = PROBE_TIMEOUT) -> bool:
    """探测能否连上。返回 True 表示网络可达（HTTP 4xx/5xx 也算可达）。"""
    try:
        _request_once(url, timeout=timeout)
        _available[_host(url)] = True
        return True
    except urllib.error.HTTPError:
        _available[_host(url)] = True
        return True
    except Exception:
        _available[_host(url)] = False
        return False


def fetch(
    url: str,
    *,
    headers: dict | None = None,
    data: bytes | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    label: str | None = None,
) -> str:
    """发起请求；失败时暂停并提示用户。"""
    host = _host(url)
    label = label or host

    if _available.get(host):
        return _request_once(url, headers=headers, data=data, timeout=timeout)

    while True:
        try:
            text = _request_once(url, headers=headers, data=data, timeout=timeout)
            _available[host] = True
            return text
        except NetworkError as e:
            if not _interactive:
                raise
            choice = _pause_for_vpn(label, host, str(e))
            if choice == "retry":
                continue
            if choice == "skip":
                raise Skipped(url) from e
            raise Cancelled() from e


def proxy_status() -> str:
    """返回当前系统代理描述，用于提示与自检。"""
    try:
        proxies = urllib.request.getproxies()
    except Exception:
        return "无法读取代理设置"
    value = proxies.get("https") or proxies.get("http")
    return value or "未检测到系统代理"


def _pause_for_vpn(label: str, host: str, reason: str) -> str:
    print()
    print(" " + ui.c("─" * (ui.term_width() - 2), "gray"))
    print(" " + ui.c(f"无法连接：{label}", "red"))
    if label != host:
        print(" " + ui.c(host, "gray"))
    print()
    print(" " + ui.c(f"原因：{reason}", "gray"))
    print(" " + ui.c(f"系统代理：{proxy_status()}", "gray"))
    print()
    print(" " + ui.c("网络不通，可能需要 VPN。", "yellow"))
    print(
        " "
        + ui.c(
            "请打开 Outline，连接节点，并开启「系统代理」，然后按 R 重试。",
            "yellow",
        )
    )
    print()
    print(" " + ui.c("[R] 重试   [S] 跳过   [Q] 取消", "gray"))
    print(" › ", end="", flush=True)
    key = getkey_lower()
    print()
    if key == "s":
        return "skip"
    if key == "q":
        return "cancel"
    return "retry"
