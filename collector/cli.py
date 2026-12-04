"""入口：无参数启动即进入单键菜单。

设计约定：所有功能都必须能从菜单进入；命令行参数只是等价的快捷方式，
不允许出现「只能靠参数使用」的功能。
"""

from __future__ import annotations

import sys


def _setup_io() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def main() -> int:
    _setup_io()

    # 非交互自检：供脚本/CI 使用，等价于菜单里的「6 自检」
    if "--selftest" in sys.argv:
        from src.db import Store
        from src.ui.diagnostics import run_diagnostics

        store = Store()
        try:
            return 1 if run_diagnostics(store, interactive=False) else 0
        finally:
            store.close()

    from src.db import Store
    from src.ui.menu import main_menu

    store = Store()
    try:
        main_menu(store)
    except KeyboardInterrupt:
        print("\n\n  已中断。")
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
