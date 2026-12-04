"""主菜单：全部单键操作。"""

from __future__ import annotations

from src import corpus, index, net
from src.config import CBDB_BASE, CBDB_INTERVAL, OUT_DIR
from src.db import Store
from src.export import list_collected
from src.sources import ctext, daizhige, wikisource
from src.ui import console as ui
from src.ui.diagnostics import run_diagnostics
from src.ui.flow import collect_flow
from src.ui.keys import getkey_lower


def main_menu(store: Store) -> None:
    net.set_interactive(True)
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
                ("3", "语料库维护", "后台功能，日常无需进入"),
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
                _show_corpus()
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


def _show_corpus() -> None:
    while True:
        ui.clear()
        st = corpus.stats()
        dz = daizhige.stats()
        idx = index.stats()
        ui.header("语料库维护", "后台功能，日常收集无需进入")
        print()
        ui.box(
            [
                f"殆知阁：{'已同步' if dz['synced'] else '未同步'}"
                f"　{dz['files']} 文件 / {dz['mb']} MB",
                f"维基文库缓存：{st['count']} 篇 / {st['chars']} 字",
                f"全文索引：{'已建立' if idx['exists'] else '未建立'}"
                f"　{idx['docs']} 文档 / {idx['chars']} 字",
                f"上次索引：{idx['last_index_at'] or '—'}",
            ],
            title="状态",
        )
        print()
        ui.info("语料库由收集流程自动读写，普通用户无需手动操作。")
        print()
        ui.footer("[S] 同步并更新索引　[Enter] 返回")
        print(" › ", end="", flush=True)
        key = getkey_lower()
        print()

        if key in ("\n", "q"):
            return
        if key == "s":
            _sync_daizhige()


def _sync_daizhige() -> None:
    ui.info("正在同步殆知阁，首次约 400MB，可能需要几分钟 …")
    print()
    try:
        daizhige.sync(
            on_line=lambda line: print("  " + ui.truncate(line, ui.term_width() - 4))
        )
    except Exception as e:
        print()
        ui.error(f"同步失败：{e}")
        ui.pause()
        return

    print()
    ui.ok("同步完成")

    _update_index(incremental=True)
    _quick_search_test()
    ui.pause()


def _update_index(incremental: bool) -> None:
    ui.info("正在" + ("更新" if incremental else "重建") + "索引 …")
    print()

    def progress(n: int) -> None:
        print(f"\r  已处理 {n} 个文档", end="", flush=True)

    try:
        result = index.build(incremental=incremental, on_progress=progress)
    except Exception as e:
        print()
        ui.error(f"索引失败：{e}")
        return

    print()
    ui.ok(
        f"索引：新增 {result['added']}　更新 {result['updated']}　"
        f"删除 {result['removed']}　跳过 {result['skipped']}"
    )
    ui.info(f"当前共 {result['docs']} 文档 / {result['chars']} 字")


def _quick_search_test() -> None:
    people = list_collected()
    keyword = people[0] if people else "史记"

    print()
    hits = index.search(keyword, limit=3)
    if not hits:
        ui.warn(f"检索测试：「{keyword}」未命中，索引可能未生效")
        return

    ui.ok(f"检索测试：「{keyword}」命中 {len(hits)} 条")
    for item in hits[:3]:
        label = item["book"]
        if item["chapter"]:
            label += f" / {item['chapter']}"
        print(
            "   "
            + ui.truncate(
                f"{label}：{item['snippet'].replace(chr(10), ' ')}",
                ui.term_width() - 5,
            )
        )


def _list_cached() -> None:
    rows = corpus.list_cached()
    ui.clear()
    ui.header("缓存列表", f"共 {len(rows)} 篇")
    print()
    if not rows:
        ui.info("暂无缓存")
    else:
        for row in rows[:20]:
            title = ui.pad(str(row.get("title", "")), 26)
            chars = str(row.get("chars", 0))
            saved = str(row.get("saved_at", ""))[:10]
            print(f"  {title}{chars:>8} 字  {ui.c(saved, 'gray')}")
        if len(rows) > 20:
            print()
            ui.info(f"仅显示最近 20 篇，共 {len(rows)} 篇")
    ui.pause()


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
