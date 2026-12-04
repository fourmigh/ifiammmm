"""按标题或关键词取维基文库页面，写入本地语料库。

这是调试/维护脚本，普通用户不需要使用（收集流程会自动取文）。

用法：
    python scripts/fetch_page.py 宋史/卷338
    python scripts/fetch_page.py --search 苏轼
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import corpus, net
from src.sources import wikisource


def main() -> int:
    net.set_interactive(True)
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 1

    if args[0] == "--search":
        if len(args) < 2:
            print("缺少关键词")
            return 1
        for item in wikisource.search(args[1], limit=10):
            print(" ", item.get("title", ""))
        return 0

    title = " ".join(args).strip()
    cached = corpus.load_page(title)
    if cached is not None:
        print(f"缓存命中：{title}（{len(cached)} 字）")
        return 0

    real_title, text = wikisource.page_text(title)
    if not text.strip():
        print(f"页面不存在或为空：{title}")
        return 1

    path = corpus.save_page(real_title, text)
    print(f"已保存：{real_title}（{len(text)} 字）")
    print(path)
    if len(text.strip()) < 50:
        print("注意：内容很少，可能是目录页或重定向页。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
