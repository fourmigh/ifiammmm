"""为某个人物建立 FTS5 索引。

用法：
    python -m chat.build_index 苏轼
    python -m chat.build_index 苏轼 --script trad
"""

from __future__ import annotations

import sys
import time

from chat.dialog import SCRIPT_LABELS, build_index_for, find_export, index_path


def main() -> int:
    args = sys.argv[1:]
    script = "simp"
    if "--script" in args:
        i = args.index("--script")
        script = args[i + 1] if i + 1 < len(args) else "simp"
        args = args[:i] + args[i + 2 :]

    name = args[0] if args else "苏轼"

    export = find_export(name, script)
    if not export:
        print(f"未找到导出文件：{name}（{script}）")
        print("请先在 collector 里导出 RAG JSONL")
        return 1

    db_path = index_path(name, script)

    print(f"人物：{name}")
    print(f"字体：{SCRIPT_LABELS.get(script, script)}")
    print(f"导出：{export}")
    print(f"索引：{db_path}")
    print()

    start = time.time()
    result = build_index_for(name, script)
    print(f"完成：{result['chunks']} 块，耗时 {time.time() - start:.1f} 秒")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
