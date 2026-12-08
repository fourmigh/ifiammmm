"""LLM 统一接口。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


class LLMError(RuntimeError):
    """LLM 调用失败。"""


@dataclass
class Message:
    role: str  # system / user / assistant
    content: str


@dataclass
class LLMResponse:
    text: str
    reasoning: str = ""
    model: str = ""
    tokens: dict = field(default_factory=dict)
    raw: dict | None = None


class LLMProvider(Protocol):
    name: str
    model: str

    def chat(
        self,
        messages: list[Message],
        *,
        temperature: float = 0.7,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        ...
