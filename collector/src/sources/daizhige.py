"""殆知阁古代文献同步（GitHub 仓库，sparse checkout）。

仓库：https://github.com/garychowcmu/daizhigev20
全量约 2.1 GB；用 depth=1 + partial clone + sparse-checkout 只拉需要的目录。
"""

from __future__ import annotations

import json
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from src.config import CORPUS_DIR, USER_AGENT

REPO = "https://github.com/garychowcmu/daizhigev20.git"
TARGET = CORPUS_DIR / "daizhige"

# 默认同步：正史 + 野史笔记 + 子部笔记 + 四库别集（作品）
DEFAULT_PATHS = [
    "史藏/正史",
    "史藏/志存记录",
    "子藏/笔记",
    "集藏/四库别集",
]

# 后续阶段（诗词）可追加
OPTIONAL_PATHS = [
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
    """同步指定目录。优先用 git；github.com 不通时回退到 raw 下载。"""
    paths = paths or DEFAULT_PATHS
    try:
        _sync_git(paths, on_line)
    except DaizhigeError as e:
        if on_line:
            on_line(f"git 方式失败（{e}），改用 raw 下载 …")
        download_paths(paths, on_line=on_line)


def _sync_git(paths: list[str], on_line=None) -> None:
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


# ------------------------------------------------------------------ raw 下载


def _http_get(url: str, *, binary: bool = False):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read() if binary else resp.read().decode("utf-8", "replace")


def _list_files(rel_path: str) -> list[str]:
    """列出目录下的文件（相对路径）。优先用本地 git tree，回退 GitHub API。"""
    if TARGET.exists() and (TARGET / ".git").exists():
        result = subprocess.run(
            [
                "git",
                "-C",
                str(TARGET),
                "ls-tree",
                "-r",
                "--name-only",
                "HEAD",
                "--",
                rel_path,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode == 0:
            prefix = rel_path.rstrip("/") + "/"
            return [line for line in result.stdout.splitlines() if line.startswith(prefix)]

    # 回退：GitHub API
    files: list[str] = []
    page = 1
    while True:
        quoted = urllib.parse.quote(rel_path)
        url = (
            "https://api.github.com/repos/garychowcmu/daizhigev20/contents/"
            f"{quoted}?ref=master&per_page=100&page={page}"
        )
        try:
            data = json.loads(_http_get(url))
        except (urllib.error.URLError, json.JSONDecodeError) as e:
            raise DaizhigeError(f"无法列出 {rel_path}：{e}") from e
        if not isinstance(data, list):
            raise DaizhigeError(f"无法列出 {rel_path}：{data}")
        files.extend(
            f"{rel_path}/{item['name']}"
            for item in data
            if item.get("type") == "file"
        )
        if len(data) < 100:
            break
        page += 1
    return files


def _raw_url(rel_file: str) -> str:
    return (
        "https://raw.githubusercontent.com/garychowcmu/daizhigev20/master/"
        f"{urllib.parse.quote(rel_file)}"
    )


def download_paths(paths: list[str], *, on_line=None, workers: int = 5) -> None:
    """用本地 tree 列文件 + raw 下载，作为 git 不可用时的回退。"""
    for rel in paths:
        if on_line:
            on_line(f"列出文件：{rel} …")
        files = _list_files(rel)
        target = TARGET / rel
        target.mkdir(parents=True, exist_ok=True)

        def fetch(rel_file: str) -> str:
            dst = TARGET / rel_file
            if dst.exists():
                return "skip"
            dst.parent.mkdir(parents=True, exist_ok=True)
            data = _http_get(_raw_url(rel_file), binary=True)
            dst.write_bytes(data)
            return "ok"

        done = 0
        failed = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(fetch, item) for item in files]
            for future in as_completed(futures):
                done += 1
                try:
                    future.result()
                except Exception as e:
                    failed += 1
                    if on_line and failed <= 5:
                        on_line(f"下载失败：{e}")
                if on_line and done % 50 == 0:
                    on_line(f"{rel}：{done}/{len(files)}")
                time.sleep(0.02)

        if on_line:
            on_line(f"{rel} 完成：{len(files)} 个文件，失败 {failed}")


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
