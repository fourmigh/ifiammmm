"""按配置选择 LLM provider。"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .base import LLMProvider
from .openai_compat import OpenAICompatProvider

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"


def load_config(path: str | Path | None = None) -> dict:
    target = Path(path) if path else CONFIG_PATH
    if not target.exists():
        raise FileNotFoundError(f"配置文件不存在：{target}")
    return json.loads(target.read_text(encoding="utf-8"))


def get_provider(config: dict | None = None, *, name: str | None = None) -> LLMProvider:
    cfg = config or load_config()
    llm = cfg.get("llm", {})
    key = name or llm.get("provider", "ollama")
    spec = (llm.get("providers") or {}).get(key)
    if not spec:
        raise ValueError(f"未找到 provider：{key}")

    kind = spec.get("kind", "openai_compat")
    timeout = int(spec.get("timeout", 120))

    if kind != "openai_compat":
        raise ValueError(f"未知的 provider 类型：{kind}")

    api_key = ""
    env_name = spec.get("api_key_env")
    if env_name:
        api_key = os.environ.get(env_name, "")

    extra_body = dict(spec.get("extra_body") or {})
    if "thinking" in spec:
        extra_body["thinking"] = {
            "type": "enabled" if spec["thinking"] else "disabled"
        }

    return OpenAICompatProvider(
        base_url=spec["base_url"],
        model=spec["model"],
        api_key=api_key,
        name=key,
        timeout=timeout,
        extra_body=extra_body,
    )
