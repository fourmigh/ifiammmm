"""终端渲染：颜色、清屏、中文宽度对齐、卡片与分隔线。"""

from __future__ import annotations

import os
import re
import shutil
import sys
import unicodedata

# 在 Windows 上启用 ANSI 转义序列
if os.name == "nt":
    os.system("")

_ANSI = {
    "reset": "\x1b[0m",
    "bold": "\x1b[1m",
    "dim": "\x1b[2m",
    "red": "\x1b[31m",
    "green": "\x1b[32m",
    "yellow": "\x1b[33m",
    "blue": "\x1b[34m",
    "magenta": "\x1b[35m",
    "cyan": "\x1b[36m",
    "gray": "\x1b[90m",
}

_COLOR_ON = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


def c(text: str, *styles: str) -> str:
    """给文本套 ANSI 样式；非 TTY 时原样返回。"""
    if not _COLOR_ON:
        return text
    prefix = "".join(_ANSI.get(s, "") for s in styles)
    return f"{prefix}{text}{_ANSI['reset']}" if prefix else text


def width(text: str) -> int:
    """按终端显示宽度计算字符串长度（中文/全角按 2）。"""
    total = 0
    for ch in text:
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            total += 2
        elif unicodedata.combining(ch):
            total += 0
        else:
            total += 1
    return total


def pad(text: str, target: int, align: str = "left") -> str:
    """按显示宽度补齐空格。align: left / right。"""
    fill = max(0, target - width(text))
    if align == "right":
        return " " * fill + text
    return text + " " * fill


def truncate(text: str, limit: int) -> str:
    """按显示宽度截断，超出部分以 … 结尾。"""
    if width(text) <= limit:
        return text
    out = ""
    used = 0
    for ch in text:
        w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if used + w > limit - 1:
            break
        out += ch
        used += w
    return out + "…"


def term_width(default: int = 74) -> int:
    cols = shutil.get_terminal_size((80, 24)).columns
    return max(60, min(cols, 100)) if cols else default


def clear() -> None:
    print("\x1b[2J\x1b[H", end="")


def line(char: str = "─", color: str = "gray") -> str:
    return c(char * (term_width() - 2), color)


def header(title: str, subtitle: str | None = None) -> None:
    print(line("═", "cyan"))
    print(" " + c(title, "bold", "cyan"))
    if subtitle:
        print(" " + c(subtitle, "gray"))
    print(line("═", "cyan"))


def footer(hint: str = "") -> None:
    print(line("─", "gray"))
    print(" " + c(hint, "gray"))


def box(lines: list[str], title: str | None = None) -> None:
    """画一个简单的方框，内容按 ANSI 剥离后的宽度对齐。"""
    inner = term_width() - 4
    top = "┌" + "─" * (term_width() - 2) + "┐"
    bottom = "└" + "─" * (term_width() - 2) + "┘"
    print(c(top, "cyan"))
    if title:
        print(
            c("│ ", "cyan")
            + c(title, "bold")
            + " " * max(0, inner - width(title) + 1)
            + c("│", "cyan")
        )
        print(c("├" + "─" * (term_width() - 2) + "┤", "cyan"))
    for raw in lines:
        visible = _strip_ansi(raw)
        if width(visible) > inner:
            raw = truncate(visible, inner)
            visible = raw
        print(
            c("│ ", "cyan")
            + raw
            + " " * max(0, inner - width(visible))
            + " "
            + c("│", "cyan")
        )
    print(c(bottom, "cyan"))


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def ask(prompt: str) -> str:
    """行输入（用于必须打字的场景，如姓名）。"""
    try:
        return input(c("  " + prompt + " › ", "yellow")).strip()
    except (EOFError, KeyboardInterrupt):
        return ""


def pause(message: str = "按任意键继续") -> None:
    from src.ui.keys import getkey

    print()
    print(" " + c(message + " …", "gray"), end="", flush=True)
    getkey()
    print()


def info(text: str) -> None:
    print(" " + c("· ", "gray") + text)


def ok(text: str) -> None:
    print(" " + c("✓ ", "green") + text)


def warn(text: str) -> None:
    print(" " + c("! ", "yellow") + text)


def error(text: str) -> None:
    print(" " + c("✗ ", "red") + text)


def progress(current: int, total: int, label: str = "") -> None:
    """单行覆盖式进度提示。"""
    line_text = f" {label} ({current}/{total})"
    print("\r" + c(truncate(line_text, term_width() - 2), "gray"), end="", flush=True)
    if current >= total:
        print()
