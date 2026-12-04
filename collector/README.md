# 如果我是某某某 · collector

古籍人物资料收集工具：输入人物姓名 → 同名消歧 → 收集正史、作品与野史。

## 运行

```powershell
cd collector
python cli.py
```

## 设计约定

**所有功能都必须能从菜单进入；命令行参数只是等价的快捷方式。**
不允许出现「只能靠记参数才能用」的功能。新增能力时，先加菜单项，再加参数。

| 菜单 | 功能 | 等价命令 |
|---|---|---|
| `1` | 收集人物资料 | — |
| `2` | 查看已有资料 | — |
| `3` | 管理语料库（M2） | — |
| `4` | CTEXT 账号 | `python scripts/ctext_login.py --check` |
| `5` | 设置（M6） | — |
| `6` | 自检 | `python cli.py --selftest` |
| `Q` | 退出 | — |

## 自检做什么

| 项 | 内容 |
|---|---|
| 运行环境 | Python 版本、终端宽度、输出目录可写 |
| CBDB | 检索「苏轼」、解析人物详情 |
| CTEXT | 登录态、取《论语·学而》；未登录时询问并引导登录 |
| 离线语料 | M2 实现前标记为跳过 |

## 目录

```
collector/
├─ cli.py                  # 入口
├─ src/
│  ├─ config.py            # 路径与常量
│  ├─ db.py                # SQLite（CBDB 缓存 / 后续全文索引）
│  ├─ entity.py            # 人物实体模型
│  ├─ export.py            # 落盘
│  ├─ sources/
│  │  ├─ cbdb.py           # CBDB 候选与详情
│  │  └─ ctext.py          # CTEXT 登录、书目、取正文
│  └─ ui/
│     ├─ console.py        # 颜色 / 中文宽度 / 卡片
│     ├─ keys.py           # 跨平台单键读取
│     ├─ menu.py           # 主菜单
│     ├─ flow.py           # 收集向导
│     └─ diagnostics.py    # 自检
├─ scripts/
│  └─ ctext_login.py       # CTEXT 登录（密码不落盘）
├─ data/                   # 本地缓存（git 忽略）
└─ out/                    # 收集结果（git 忽略）
```

## 进度

- [x] M1 单键菜单 + CBDB 同名消歧 + 实体确认
- [x] CTEXT 登录与客户端
- [x] 菜单化自检
- [ ] M2 语料同步 + FTS5 全文索引
- [ ] M3 正史定位
- [ ] M4 作品定位
- [ ] M5 野史检索
- [ ] M6 导出与参数模式
