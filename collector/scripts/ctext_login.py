"""CTEXT 登录脚本：账号密码只在本机终端输入，不写入任何文件。

用法：
    python scripts/ctext_login.py            # 登录并保存 cookie
    python scripts/ctext_login.py --debug    # 逐步诊断登录流程
    python scripts/ctext_login.py --check    # 只看当前登录状态
    python scripts/ctext_login.py --logout   # 清除本地 cookie
"""

from __future__ import annotations

import getpass
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.sources import ctext


def _read_credentials() -> tuple[str, str] | None:
    print("提示：密码只在本机终端输入，不会保存到任何文件；只保存登录后的 cookie。")
    print()
    username = input("账号（用户名，不是邮箱时请用用户名）: ").strip()
    if not username:
        print("账号为空，已取消。")
        return None
    password = getpass.getpass("密码（输入时不回显）: ")
    if not password:
        print("密码为空，已取消。")
        return None
    return username, password


def _print_details(details: dict) -> None:
    print()
    print("诊断过程：")
    for i, step in enumerate(details.get("steps", []), 1):
        print(f"  {i}. {step}")

    cookies = details.get("cookies") or []
    print()
    print(f" cookie 列表（{len(cookies)} 个）：")
    for name in cookies:
        print(f"   - {name}")

    sent = details.get("api_cookie_sent") or ""
    print()
    print(f" 发往 api.ctext.org 的 Cookie 头：长度 {len(sent)} 字符（不显示内容，避免泄露会话）")

    status = details.get("api_status")
    print(f" api.ctext.org getstatus：{status}")

    if details.get("error"):
        print()
        print(f" 错误：{details['error']}")


def main() -> int:
    args = sys.argv[1:]

    if "--logout" in args:
        ctext.clear_cookies()
        print("已清除本地 cookie。")
        return 0

    if "--check" in args:
        session = ctext.load_session()
        if session is None:
            print("未登录：本地没有 cookie 文件。")
            return 1
        try:
            status = session.status()
        except ctext.CtextError as e:
            print(f"检查失败：{e}")
            return 1
        print(f"getstatus：{status}")
        print("已登录。" if session.is_logged_in() else "登录态已失效，请重新登录。")
        return 0 if session.is_logged_in() else 1

    creds = _read_credentials()
    if creds is None:
        return 1
    username, password = creds

    if "--debug" in args:
        print()
        print("正在诊断登录流程 …")
        details = ctext.diagnose_login(username, password)
        _print_details(details)
        print()
        if details.get("site_logged_in") and str((details.get("api_status") or {}).get("loggedin", "")).lower() == "true":
            print("结论：登录成功，且 API 已识别登录态。")
            return 0
        if details.get("site_logged_in"):
            print("结论：ctext.org 已登录，但 API 未识别。问题在子域 cookie 或 API 校验。")
            return 2
        print("结论：ctext.org 母站登录失败。问题在账号密码或被风控。")
        return 1

    print()
    print("正在登录 ctext.org …")
    try:
        session = ctext.login(username, password)
    except ctext.CtextError as e:
        print(f"登录失败：{e}")
        print()
        print("可以运行 python scripts/ctext_login.py --debug 查看逐步诊断。")
        return 1

    print("登录成功。")
    print(f"cookie 已保存到：{ctext.COOKIE_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
