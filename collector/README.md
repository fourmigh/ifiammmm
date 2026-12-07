# 如果我是某某某 · collector

古籍人物资料收集工具：输入人物姓名 → 同名消歧 → 收集正史、作品与野史。

## 运行

```powershell
cd collector
python cli.py
```

## 网络

- Python 的 TLS 握手在部分网络下会被重置，此时自动回退到系统 `curl`
- 连不上时会暂停，提示确认 VPN 已连接，按 `R` 重试 / `S` 跳过
- 本地语料（殆知阁）不依赖网络

## 设计约定

**所有功能都必须能从菜单进入；命令行参数只是等价的快捷方式。**
不允许出现「只能靠记参数才能用」的功能。新增能力时，先加菜单项，再加参数。

| 菜单 | 功能 | 等价命令 |
|---|---|---|
| `1` | 收集人物资料 | — |
| `2` | 查看已有资料 | — |
| `3` | 语料库维护（同步 / 重建索引 / 测试检索） | `python scripts/fetch_page.py` |
| `4` | CTEXT 账号 | `python scripts/ctext_login.py --check` |
| `5` | 设置（M6） | — |
| `6` | 自检 | `python cli.py --selftest` |
| `Q` | 退出 | — |

调试脚本：`python scripts/locate.py 苏轼`（只定位不收集）

> `S` 一次完成：同步殆知阁 → 增量索引 → 检索测试。

## 自检做什么

| 项 | 内容 |
|---|---|
| 运行环境 | Python 版本、终端宽度、输出目录可写 |
| CBDB | 检索「苏轼」、解析人物详情 |
| CTEXT | 登录态、取《论语·学而》；未登录时询问并引导登录 |
| 网络 | 系统代理状态、维基文库与 Kanripo 连通性 |
| 离线语料 | 标记为跳过 |

## 目录

```
collector/
├─ cli.py                  # 入口
├─ src/
│  ├─ config.py            # 路径与常量
│  ├─ net.py               # 统一网络层（失败暂停，提示开 VPN）
│  ├─ db.py                # SQLite（CBDB 缓存 / 后续全文索引）
│  ├─ corpus.py            # 本地语料缓存（corpus/wikisource）
│  ├─ entity.py            # 人物实体模型
│  ├─ extract.py           # 本传切分、旁及提取
│  ├─ locate.py            # 正史定位（本传 / 旁及 / 整卷扫描）
│  ├─ index.py             # FTS5 全文索引（逐字 + 繁简归一）
│  ├─ export.py            # 落盘与 manifest
│  ├─ sources/
│  │  ├─ cbdb.py           # CBDB 候选与详情
│  │  ├─ ctext.py          # CTEXT 登录、书目、取正文
│  │  ├─ daizhige.py       # 殆知阁 sparse checkout 同步
│  │  ├─ unofficial.py     # 野史检索（志存记录 / 子部笔记）
│  │  ├─ wikidata.py       # 补「字」（P1782）等
│  │  ├─ wikisource.py     # 搜索、批量取文、wikitext 清洗
│  │  └─ works.py          # 作品定位（四库别集匹配）
│  └─ ui/
│     ├─ console.py        # 颜色 / 中文宽度 / 卡片
│     ├─ keys.py           # 跨平台单键读取
│     ├─ menu.py           # 主菜单 / 语料库 / CTEXT / 设置
│     ├─ flow.py           # 收集向导（消歧 → 正史 → 旁及）
│     └─ diagnostics.py    # 自检
├─ scripts/
│  ├─ ctext_login.py       # CTEXT 登录（密码不落盘）
│  ├─ locate.py            # 只定位，不落盘
│  └─ fetch_page.py        # 按标题取维基文库页面（调试）
├─ corpus/                 # 本地语料缓存（git 忽略）
├─ data/                   # 本地缓存（git 忽略）
└─ out/                    # 收集结果（git 忽略）
```

## 输出结构

```
out/人物/
├─ entity.json           # CBDB 档案 + Wikidata 补字
├─ manifest.json         # 全部条目与出处
├─ 01_正史/
│  ├─ 本传/              # 二十四史中的本人传记（本纪也算）
│  └─ 旁及/              # 二十四史其他卷提到本人的段落（按书合并）
├─ 02_野史/              # 笔记、杂史中的记载（按书合并）
└─ 03_作品/              # 本人文集、诗集（来自四库别集）
```

- `01_正史/本传`：曹操 → `三國志-卷01-曹操.txt`，苏轼 → `宋史-卷338-蘇軾.txt`
- `01_正史/旁及`：曹操 → `三國志-曹操.txt`、`後漢書-曹操.txt`
- `02_野史`：苏轼 → `东坡乌台诗案-蘇軾.txt`、`冷斋夜话-蘇軾.txt`
- `03_作品`：苏轼 → `东坡全集.txt`、`东坡乐府.txt`、`苏轼集.txt`

## 进度

- [x] M1 单键菜单 + CBDB 同名消歧 + 实体确认
- [x] 统一网络层（失败暂停，提示开 VPN）
- [x] CTEXT 登录与客户端
- [x] 菜单化自检
- [x] M2a 维基文库按需取文与缓存
- [x] M3 正史定位（本传自动定位、切传、落盘）
- [x] M3b 旁及提取（别名扩展 + 整卷扫描，按书合并）
- [x] Wikidata 补字（CBDB 缺字时自动补）
- [x] M2b 殆知阁同步 + FTS5 全文索引（1,768 文件 / 1.49 亿字）
- [x] M4 作品定位（按 CBDB 著作名匹配四库别集）
- [x] M5 野史检索（志存记录 / 子部笔记，按书合并）
- [ ] M6 导出与参数模式
