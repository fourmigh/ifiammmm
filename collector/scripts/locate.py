"""正史定位调试脚本：输入人名，看能定位到哪几卷。

用法：
    python scripts/locate.py 苏轼

注意：定位需要访问维基文库（可能需要 VPN）。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import locate, net
from src.db import Store
from src.sources import cbdb
from src.ui import console as ui


def main() -> int:
    net.set_interactive(True)
    if len(sys.argv) < 2:
        print(__doc__)
        return 1

    name = sys.argv[1].strip()
    store = Store()
    try:
        candidates = cbdb.search(name, store)
        if not candidates:
            print(f"CBDB 未收录「{name}」")
            return 1

        # 多个候选时列出，取第一个（正式流程由用户选择）
        print("候选：")
        for i, (cname, pid) in enumerate(candidates[:9], 1):
            print(f"  [{i}] {cname} #{pid}")
        print()

        entity = cbdb.load_entity(candidates[0][1], store)
        print(
            f"实体：{entity.name}　{entity.effective_dynasty()}　"
            f"{entity.birth_death()}　字：{locate.zi_of(entity) or '（无）'}"
        )
        print()

        results = locate.locate(entity)
        if not results:
            print("未在对应正史中定位到该人物。")
            print("可能原因：无独立列传、朝代映射缺失、或该人物的「字」未被收录。")
            return 1

        print("定位结果：")
        for item in results:
            role = "本传" if item["role"] == "biography" else "旁及"
            print(f"  {role}　{item['title']}　{item['chars']} 字")
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
