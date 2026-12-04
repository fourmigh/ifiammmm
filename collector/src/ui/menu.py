"""主菜单：全部单键操作。"""

from __future__ import annotations

from src import net
from src.config import CBDB_BASE, CBDB_INTERVAL, OUT_DIR
from src.db import Store
from src.export import list_collected
from src.sources import ctext
from src.ui import console as ui
from src.ui.diagnostics import run_diagnostics
from src.ui.flow import collect_flow
from src.ui.keys import getkey_lower


def main_menu(store: Store) -> None:
    while True:
        ui.clear()
        collected = list_collected()
        ctext_state = "已登录" if ctext.cookies_exist() else "未登录"
        ui.header(
            "如果我是某某某 · 资料收集",
            f"If I Am Moumoumou　·　CBDB 缓存 {store.count_people()} 人"
            f"　·　已收集 {len(collected)} 人　·　CTEXT {ctext_state}",
        )
        print()

        _render_menu(
            [
                ("1", "收集人物资料", "输入姓名，检索并确认实体"),
                ("2", "查看已有资料", f"已收集 {len(collected)} 人" if collected else "暂无"),
                ("3", "管理语料库", "M2 实现"),
                ("4", "CTEXT 账号", "登录状态与文本检查"),
                ("5", "设置", "M6 实现"),
                ("6", "自检", "环境、CBDB、CTEXT 全部检查一遍"),
                ("Q", "退出", ""),
            ]
        )

        print()
        ui.footer("按对应键执行")
        print(" › ", end="", flush=True)
        key = getkey_lower()
        print()

        try:
            if key == "1":
                collect_flow(store)
            elif key == "2":
                _show_collected(collected)
            elif key == "3":
                ui.clear()
                ui.header("管理语料库")
                print()
                ui.warn("语料同步与索引将在 M2 实现。")
                ui.pause()
            elif key == "4":
                _show_ctext()
            elif key == "5":
                _show_settings()
            elif key == "6":
                ui.clear()
                run_diagnostics(store, interactive=True)
                ui.pause()
            elif key == "q":
                ui.clear()
                ui.info("再见。")
                return
        except net.Cancelled:
            print()
            ui.warn("已取消当前操作。")
        except KeyboardInterrupt:
            print()
            ui.warn("已中断。")


def _render_menu(items: list[tuple[str, str, str]]) -> None:
    for key, title, hint in items:
        marker = ui.c(f"[{key}]", "yellow")
        text = ui.c(title, "bold") if key != "Q" else title
        suffix = f"　{ui.c(hint, 'gray')}" if hint else ""
        print(f"  {marker} {text}{suffix}")


def _show_collected(collected: list[str]) -> None:
    ui.clear()
    ui.header("已有资料")
    print()
    if not collected:
        ui.info("还没有收集任何人物。")
        ui.pause()
        return

    from src.entity import Entity  # 延迟导入，避免循环

    for i, name in enumerate(collected, 1):
        print(f"  {ui.c(f'[{i}]', 'yellow')} {name}")
    print()
    ui.info(f"输出目录：{OUT_DIR}")
    ui.pause()


def _show_ctext() -> None:
    ui.clear()
    ui.header("CTEXT 账号")
    print()

    session = ctext.load_session()
    if session is None:
        ui.warn("未登录：本地没有 cookie 文件。")
        print()
        ui.info("在本机终端运行：python scripts/ctext_login.py")
        ui.info("密码只在终端输入、不落盘，只保存登录后的 cookie。")
        ui.info("说明：CTEXT 没有 API key 申请入口，认证靠登录态。")
        ui.pause()
        return

    ui.info("正在验证登录态 …")
    try:
        status = session.status()
    except ctext.CtextError as e:
        print()
        ui.error(str(e))
        ui.info("可重新运行 python scripts/ctext_login.py 刷新 cookie。")
        ui.pause()
        return

    logged_in = str(status.get("loggedin", "")).lower() == "true"
    subscriber = str(status.get("subscriber", "")).lower() == "true"

    print()
    ui.box(
        [
            f"登录态：{'已登录' if logged_in else '未登录 / 已失效'}",
            f"订阅：{'订阅用户' if subscriber else '普通账号'}",
            f"cookie：{ctext.COOKIE_FILE}",
        ],
        title="CTEXT 状态",
    )
    print()
    if logged_in:
        ui.ok("可以调用 gettext 获取正文。")
    else:
        ui.warn("登录态无效，请重新运行 scripts/ctext_login.py。")
    print()
    ui.footer("T 测试取文　C 清除 cookie　Enter 返回")

    print(" › ", end="", flush=True)
    key = getkey_lower()
    print()

    if key == "c":
        ctext.clear_cookies()
        ui.ok("已清除本地 cookie。")
        ui.pause()
        return
    if key != "t":
        return

    ui.info("尝试取《论语·学而》…")
    try:
        title, paras = session.text("ctp:analects/xue-er")
        ui.ok(f"《{title}》共 {len(paras)} 段")
        if paras:
            ui.info("首段：" + paras[0][:80])
    except ctext.CtextError as e:
        ui.error(str(e))
    ui.pause()


def _show_settings() -> None:
    ui.clear()
    ui.header("设置")
    print()
    ui.box(
        [
            f"输出目录　{OUT_DIR}",
            f"CBDB 接口　{CBDB_BASE}",
            f"请求间隔　{CBDB_INTERVAL} 秒",
        ],
        title="当前配置",
    )
    print()
    ui.warn("设置项的编辑功能将在 M6 实现。")
    ui.pause()
