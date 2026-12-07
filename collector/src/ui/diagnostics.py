"""自检：环境 / CBDB / CTEXT / 离线语料。

菜单和命令行参数共用同一套逻辑：
- 交互模式（菜单）：CTEXT 未登录时询问并直接引导登录
- 非交互模式（--selftest）：只报告状态，不提问、不登录
"""

from __future__ import annotations

import getpass
import platform

from src import index, net
from src.config import CBDB_BASE, CBDB_INTERVAL, DATA_DIR, DB_PATH, OUT_DIR
from src.db import Store
from src.sources import cbdb, ctext, daizhige
from src.ui import console as ui
from src.ui.keys import getkey_lower


class Tally:
    def __init__(self) -> None:
        self.ok = 0
        self.fail = 0
        self.skip = 0

    def pass_(self, msg: str) -> None:
        self.ok += 1
        ui.ok(msg)

    def fail_(self, msg: str) -> None:
        self.fail += 1
        ui.error(msg)

    def skip_(self, msg: str) -> None:
        self.skip += 1
        print(" " + ui.c("– " + msg, "gray"))


def run_diagnostics(store: Store, interactive: bool = True) -> int:
    """执行自检，返回失败项数量。"""
    t = Tally()
    net.set_interactive(interactive)

    ui.header("自检", "环境 · CBDB · CTEXT · 网络 · 离线语料")
    print()

    # ---------------------------------------------------------- 1 运行环境
    print(" " + ui.c("[1/5] 运行环境", "bold"))
    print(f"   Python {platform.python_version()}　{platform.system()}")
    print(f"   终端宽度 {ui.term_width()}　输出目录 {OUT_DIR}")
    try:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        probe = OUT_DIR / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        t.pass_("输出目录可写")
    except OSError as e:
        t.fail_(f"输出目录不可写：{e}")

    # ---------------------------------------------------------- 2 CBDB
    print()
    print(" " + ui.c("[2/5] CBDB", "bold"))
    try:
        candidates = cbdb.search("苏轼", store)
        if candidates:
            t.pass_(f"检索可用，「苏轼」命中 {len(candidates)} 个候选")
            entity = cbdb.load_entity(candidates[0][1], store)
            t.pass_(
                f"详情解析：{entity.name}　{entity.effective_dynasty()}　"
                f"{entity.birth_death()}　{entity.alias_line()}"
            )
        else:
            t.fail_("检索返回空结果")
    except cbdb.CbdbError as e:
        t.fail_(str(e))

    # ---------------------------------------------------------- 3 CTEXT
    print()
    print(" " + ui.c("[3/5] CTEXT", "bold"))

    session = ctext.load_session()
    if session is not None and not session.is_logged_in():
        ui.info("本地 cookie 存在，但 api.ctext.org 未识别登录态")
        ui.info("可能是 cookie 未跨子域，运行 scripts/ctext_login.py --debug 可定位")
        session = None

    if session is None:
        if interactive and _ask_yes_no("CTEXT 尚未登录，现在登录吗"):
            session = _login_flow()
        if session is None:
            t.skip_("CTEXT 未登录，跳过（可稍后在菜单里登录）")
        else:
            _check_ctext(session, t)
    else:
        t.pass_("本地 cookie 有效")
        _check_ctext(session, t)

    # ---------------------------------------------------------- 4 网络
    print()
    print(" " + ui.c("[4/5] 网络", "bold"))
    print(f"   系统代理：{net.proxy_status()}")
    targets = [
        (
            "维基文库",
            "https://zh.wikisource.org/w/api.php?action=query&titles=%E5%AE%8B%E5%8F%B2&format=json",
        ),
        (
            "Kanripo(GitHub)",
            "https://raw.githubusercontent.com/kanripo/KR1a0001/master/KR1a0001_001.txt",
        ),
    ]
    for name, url in targets:
        if net.probe(url):
            t.pass_(f"{name} 可连接")
        else:
            t.skip_(f"{name} 无法连接（请确认 VPN 已连接）")

    # ---------------------------------------------------------- 5 离线语料
    print()
    print(" " + ui.c("[5/5] 离线语料", "bold"))
    dz = daizhige.stats()
    idx = index.stats()
    if dz["synced"]:
        t.pass_(f"殆知阁：{dz['files']} 文件 / {dz['mb']} MB")
    else:
        t.skip_("殆知阁：未同步（可在「语料库维护」里同步）")
    if idx["exists"]:
        t.pass_(f"全文索引：{idx['docs']} 文档 / {idx['chars']} 字")
    else:
        t.skip_("全文索引：未建立")

    # ---------------------------------------------------------- 汇总
    print()
    ui.footer(f"通过 {t.ok}　失败 {t.fail}　跳过 {t.skip}")
    if t.fail:
        ui.warn("存在失败项，请按提示处理后重试")
    else:
        ui.ok("自检完成")
    return t.fail


# ------------------------------------------------------------------ CTEXT 细分


def _check_ctext(session: ctext.CtextSession, t: Tally) -> None:
    try:
        status = session.status()
    except ctext.CtextError as e:
        t.fail_(f"查询登录态失败：{e}")
        return
    t.pass_(f"登录态：loggedin={status.get('loggedin')}　subscriber={status.get('subscriber')}")

    try:
        title, paragraphs = session.text("ctp:analects/xue-er")
        if paragraphs:
            t.pass_(f"取文成功：《{title}》共 {len(paragraphs)} 段")
        else:
            t.fail_("取文成功但正文为空")
    except ctext.CtextAuthError:
        # 登录成功但正文受权限限制，不算故障
        t.skip_("正文需要 API key 或机构订阅（当前受限，非故障）")
    except ctext.CtextError as e:
        t.fail_(f"取文失败：{e}")


def _login_flow() -> ctext.CtextSession | None:
    print()
    ui.info("密码只在本机终端输入，不会保存到文件；只保存登录后的 cookie。")
    username = ui.ask("CTEXT 账号（用户名或邮箱）")
    if not username:
        ui.warn("已取消登录")
        return None
    try:
        password = getpass.getpass(" 密码（输入时不回显）: ")
    except (EOFError, KeyboardInterrupt):
        return None
    if not password:
        ui.warn("已取消登录")
        return None

    print()
    ui.info("正在登录 ctext.org …")
    try:
        session = ctext.login(username, password)
    except ctext.CtextError as e:
        ui.error(str(e))
        ui.info("可运行 python scripts/ctext_login.py --debug 查看逐步诊断")
        return None
    ui.ok(f"登录成功，cookie 已保存到 {ctext.COOKIE_FILE}")
    return session


# ------------------------------------------------------------------ 小工具


def _ask_yes_no(prompt: str, default: bool = True) -> bool:
    mark = "[Y/n]" if default else "[y/N]"
    print()
    print(f" {prompt} {mark} › ", end="", flush=True)
    key = getkey_lower()
    print()
    if key == "\n":
        return default
    return key == "y"
