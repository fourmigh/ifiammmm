"""跨平台单键读取：一次按键即返回，无需回车。"""

from __future__ import annotations

import sys


def _getkey_windows() -> str:
    import msvcrt

    while True:
        ch = msvcrt.getwch()
        if ch == "\x03":  # Ctrl+C
            raise KeyboardInterrupt
        if ch in ("\x00", "\xe0"):  # 功能键/方向键的前缀
            msvcrt.getwch()  # 吃掉第二个字节
            return ""
        if ch in ("\r", "\n"):
            return "\n"
        return ch


def _getkey_unix() -> str:
    import termios
    import tty

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    if ch == "\x03":
        raise KeyboardInterrupt
    if ch in ("\r", "\n"):
        return "\n"
    return ch


def getkey() -> str:
    """返回单个字符（小写敏感由调用方决定）。非 TTY 环境回退到 input。"""
    if not sys.stdin.isatty():
        try:
            return (input() or "\n")[0]
        except EOFError:
            return "q"
    if sys.platform == "win32":
        return _getkey_windows()
    return _getkey_unix()


def getkey_lower() -> str:
    return getkey().lower()
