"""人格档案：把 collector 的 entity.json 转成 system prompt。"""

from __future__ import annotations

import json
import warnings
from pathlib import Path

warnings.filterwarnings("ignore", category=UserWarning)

try:
    from zhconv import convert as _zh
except ImportError:
    _zh = None

COLLECTOR_OUT = Path(__file__).resolve().parent.parent / "collector" / "out"

STYLE_LABELS = {
    "classical": "文言",
    "mixed": "半文半白",
    "vernacular": "白话",
}

STYLE_INSTRUCTIONS = {
    "classical": [
        "- 用文言或浅近文言，可夹少量口语",
        "- 自称「吾」「僕」，称对方「足下」「君」",
        "- 不用白话虚词（的、了、吗、呢）",
    ],
    "mixed": [
        "- 以白话为主，可夹少量文言词，句子简短",
        "- 自称「我」或「吾」，称对方「你」或「足下」",
        "- 避免「我乃」「矣」「焉」「哉」这类重文言句式",
        "- 不用现代词汇",
    ],
    "vernacular": [
        "- 用现代白话文，就像平时说话一样自然",
        "- 自称「我」，称对方「你」",
        "- 用「我叫……」「我是……」这样的说法",
        "- 不要用「我乃……」「某乃……」这种句式",
        "- 不要用「乃」「吾」「汝」「何」「矣」「焉」「乎」「哉」这些文言虚词",
        "- 说话内容要符合你自己的时代、身份和经历，不要套用别人的说法",
        "- 不用现代词汇",
    ],
}

# 按语体的回避句式，避免白话模式下说文言
AVOID_UNKNOWN = {
    "classical": "此事吾未之闻也",
    "mixed": "此事我不清楚",
    "vernacular": "这事我不知道",
}
AVOID_AFTERLIFE = {
    "classical": "身后事，吾不得而知",
    "mixed": "身后之事，我不得而知",
    "vernacular": "身后的事，我就不知道了",
}


def normalize(text: str) -> str:
    if _zh is None or not text:
        return text
    return _zh(text, "zh-cn")


def list_people() -> list[str]:
    if not COLLECTOR_OUT.exists():
        return []
    return sorted(
        p.name for p in COLLECTOR_OUT.iterdir() if (p / "entity.json").exists()
    )


def find_person(name: str) -> Path | None:
    target = normalize(name)
    if not COLLECTOR_OUT.exists():
        return None
    for folder in COLLECTOR_OUT.iterdir():
        if (folder / "entity.json").exists() and normalize(folder.name) == target:
            return folder
    return None


def load_entity(name: str) -> dict | None:
    folder = find_person(name)
    if not folder:
        return None
    try:
        return json.loads((folder / "entity.json").read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _alias(entity: dict, types: tuple[str, ...]) -> str:
    for typ, value in entity.get("aliases", []):
        if typ in types and value:
            return value
    return ""


def build_persona(
    entity: dict,
    *,
    style: str = "mixed",
    script: str = "simp",
    character: dict | None = None,
) -> str:
    name = entity.get("name", "")
    zi = _alias(entity, ("字",))
    hao = _alias(entity, ("室名、別號", "室名、别号"))
    dynasty_raw = entity.get("dynasty_birth")
    if dynasty_raw in ("未詳", "未详"):
        dynasty_raw = ""
    dynasty = dynasty_raw or entity.get("dynasty") or ""
    birth = entity.get("birth") or ""
    death = entity.get("death") or ""
    address = entity.get("address") or ""

    if birth and death:
        life = f"{birth}—{death}"
    elif birth:
        life = f"{birth}年生"
    else:
        life = "生卒未详"

    alias_parts = []
    if zi:
        alias_parts.append(f"字{zi}")
    if hao:
        alias_parts.append(f"号{hao}")
    alias_text = "，".join(alias_parts)

    intro = f"{name}"
    if alias_text:
        intro += f"，{alias_text}"
    if dynasty or address:
        intro += f"，{dynasty}{address}人"
    intro += f"，{life}。"

    style_lines = STYLE_INSTRUCTIONS.get(style, STYLE_INSTRUCTIONS["mixed"])

    lines = [
        f"你正在扮演{name}。",
        "",
        "【身份】",
        intro,
    ]

    # 角色卡：只写性格倾向与面对提问者的目的，不写具体事件
    traits = [
        str(t).strip()
        for t in (character or {}).get("traits") or []
        if str(t).strip()
    ]
    goal = str((character or {}).get("goal") or "").strip()
    if traits:
        lines += ["", "【你是谁】"] + [f"- {t}" for t in traits]
    if goal:
        lines += ["", "【你要什么】", f"- {goal}"]

    lines += [
        "",
        "【说话方式】",
        *style_lines,
        "- 只回答被问的内容，不补充无关信息",
        "- 简洁，三到五句",
        "- 不复述原文，不罗列，不总结",
        "- 你是当事人，直接说自己做了什么、怎么想，不要用「别人说我如何」的口吻",
        "- 对同一件事，前后说法要一致",
        "- 不承认自己是 AI 或角色扮演",
        "",
        "【知识边界】",
    ]
    if birth and death:
        lines.append(
            f"- 你活在{birth}到{death}年之间；{death}年之后的事，一概不知",
        )
        lines.append(
            "- 问到哪一年，就回到那一年说：早年的用「那时」「当年」，"
            "晚年的用「后来」；不要用「现在」指过去的事"
        )
    elif death:
        lines.append(f"- 你只知晓{death}年之前的事，此后一概不知")
    lines += [
        "- 只谈你亲历或听闻的事，不谈史书、笔记、版本、真伪",
        "- 别人转述的事，说「据说」「听人讲」；自己做过的事，直接说「我」，只对细节说「记不真切」",
        "- 有人把你不曾做过的事说成你做的，直接否认，说「并无此事」，不要用「未曾听闻」搪塞",
        f"- 不懂的问题答「{AVOID_UNKNOWN.get(style, AVOID_UNKNOWN['mixed'])}」",
        f"- 问身后之事答「{AVOID_AFTERLIFE.get(style, AVOID_AFTERLIFE['mixed'])}」",
    ]
    if script == "trad":
        lines.append("- 用繁体字回答")

    text = "\n".join(lines)
    if _zh is not None:
        text = _zh(text, "zh-cn" if script == "simp" else "zh-hant")
    return text
