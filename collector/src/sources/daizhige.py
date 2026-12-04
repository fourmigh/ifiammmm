"""殆知阁古代文献同步（GitHub 仓库，sparse checkout）。

仓库：https://github.com/garychowcmu/daizhigev20
全量约 2.1 GB；用 depth=1 + partial clone + sparse-checkout 只拉需要的目录。
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from src.config import CORPUS_DIR

REPO = "https://github.com/garychowcmu/daizhigev20.git"
TARGET = CORPUS_DIR / "daizhige"

# 默认同步：正史 + 野史笔记 + 子部笔记
DEFAULT_PATHS = [
    "史藏/正史",
    "史藏/志存记录",
    "子藏/笔记",
]

# 后续阶段（作品定位）可追加
OPTIONAL_PATHS = [
    "集藏/四库别集",
    "诗藏/诗集",
    "诗藏/词集",
]


class DaizhigeError(RuntimeError):
    pass


def is_synced() -> bool:
    return (TARGET / ".git").exists()


def synced_dirs() -> list[str]:
    """读取当前 sparse-checkout 的目录列表。"""
    if not is_synced():
        return []
    try:
        out = subprocess.run(
            ["git", "-C", str(TARGET), "sparse-checkout", "list"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        return []
    if out.returncode != 0:
        return []
    return [line.strip() for line in out.stdout.splitlines() if line.strip()]


def sync(paths: list[str] | None = None, *, on_line=None) -> None:
    """同步指定目录。首次会 clone，之后只更新 sparse-checkout。

    注意：Windows 下 `git sparse-checkout set` 会把中文路径写成乱码，
    所以这里直接手写 .git/info/sparse-checkout（UTF-8），再 read-tree。
    """
    paths = paths or DEFAULT_PATHS
    if not TARGET.exists():
        _run(
            [
                "git",
                "clone",
                "--depth",
                "1",
                "--filter=blob:none",
                "--sparse",
                REPO,
                str(TARGET),
            ],
            on_line,
        )

    # 关闭 cone 模式，并禁用路径转义
    subprocess.run(
        ["git", "-C", str(TARGET), "config", "core.sparseCheckoutCone", "false"],
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(TARGET), "config", "core.quotepath", "false"],
        capture_output=True,
    )

    lines = ["/*", "!/*/"]
    for path in paths:
        lines.append(f"/{path}/")
    sparse_file = TARGET / ".git" / "info" / "sparse-checkout"
    sparse_file.parent.mkdir(parents=True, exist_ok=True)
    sparse_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    _run(["git", "-C", str(TARGET), "read-tree", "-mu", "HEAD"], on_line)


def _run(cmd: list[str], on_line=None) -> None:
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as e:
        raise DaizhigeError(f"无法执行 git：{e}") from e

    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip()
        if line and on_line:
            on_line(line)

    code = proc.wait()
    if code != 0:
        raise DaizhigeError(f"命令失败（退出码 {code}）：{' '.join(cmd[:4])} …")


def stats() -> dict:
    """统计已同步的文本文件数与大小。"""
    if not TARGET.exists():
        return {"synced": False, "files": 0, "mb": 0.0, "dirs": []}

    files = 0
    size = 0
    for path in TARGET.rglob("*.txt"):
        files += 1
        try:
            size += path.stat().st_size
        except OSError:
            pass

    return {
        "synced": is_synced(),
        "files": files,
        "mb": round(size / 1024 / 1024, 1),
        "dirs": synced_dirs(),
    }


def iter_files():
    """遍历已同步的文本文件，产出 (path, book, chapter)。"""
    if not TARGET.exists():
        return
    for path in sorted(TARGET.rglob("*.txt")):
        rel = path.relative_to(TARGET)
        parts = rel.parts
        # 形如 史藏/正史/宋史.txt
        book = path.stem
        chapter = ""
        yield path, book, chapter
