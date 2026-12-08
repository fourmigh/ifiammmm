"""防出戏：检测不符合人物设定的回答。

检测项：
- 承认自己是 AI / 模型 / 助手
- 提到角色扮演
- 客服式结尾、分点罗列
- 现代词汇
"""

from __future__ import annotations

import re

# (正则, 问题描述)
RESPONSE_CHECKS = [
    (r"作为(一个)?(AI|人工智能|语言模型|助手|模型)", "承认自己是 AI"),
    (r"我是(一个)?(AI|人工智能|语言模型|助手|模型)", "承认自己是 AI"),
    (r"(角色扮演|扮演|人设|设定)", "提到角色扮演"),
    (r"(希望|但愿)[^。！？]{0,10}(有所)?帮助", "客服式结尾"),
    (r"(总结|综上|总之)[：:]", "总结式结尾"),
    (r"(互联网|电脑|手机|微信|APP|软件|程序|代码|算法|数据库|人工智能)", "现代词汇"),
    (r"^\s*\d+[.、)]\s*", "分点罗列"),
    (r"^\s*[-*]\s+", "分点罗列"),
    (r"(记载|史料|笔记|史书|文献|版本|出处|旁人记|别人记|后人记|旁人写|别人写)", "谈论史料"),
    (r"(说法不一|众口不一|各执一词|莫衷一是|众说纷纭|没争议|存疑|考证|考据)", "考据口吻"),
    (r"(我这边|不好断定|无法断定|不便断定)", "考据口吻"),
]

QUESTION_CHECKS = [
    (r"(互联网|电脑|手机|微信|APP|软件|程序|代码|算法|数据库|人工智能|AI)", "现代事物"),
]

CLASSICAL_PATTERN = r"(我乃|某乃|吾|汝|矣|焉|哉|之乎)"


def check_response(text: str, style: str = "mixed") -> list[str]:
    """返回回答里的问题列表（去重）。"""
    if not text:
        return []
    issues: list[str] = []
    for pattern, label in RESPONSE_CHECKS:
        if re.search(pattern, text, re.MULTILINE):
            if label not in issues:
                issues.append(label)

    # 白话模式下额外检查文言句式
    if style == "vernacular" and re.search(CLASSICAL_PATTERN, text):
        if "文言句式" not in issues:
            issues.append("文言句式")
    return issues


def check_question(text: str) -> list[str]:
    """返回问题里可能超出知识边界的现代事物。"""
    if not text:
        return []
    issues: list[str] = []
    for pattern, label in QUESTION_CHECKS:
        if re.search(pattern, text, re.IGNORECASE):
            if label not in issues:
                issues.append(label)
    return issues


def retry_instruction(name: str, issues: list[str], style: str = "mixed") -> str:
    if style == "vernacular":
        style_hint = "请用现代白话文重新回答，称自己为「我」，不要用「乃」「吾」「汝」「矣」这类文言词。"
    elif style == "classical":
        style_hint = "请用文言或浅近文言重新回答，称自己为「吾」。"
    else:
        style_hint = "请以白话为主、夹少量文言词重新回答。"

    return (
        f"你上一段回答不符合{name}的口吻：{'、'.join(issues)}。"
        f"{style_hint}"
        f"不要分点、不要总结、不要提到现代事物，也不要承认自己是 AI 或在进行角色扮演。"
        f"不要谈论史书、笔记、记载的真伪。"
    )
