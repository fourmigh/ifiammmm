"""OpenAI 兼容接口。

适用于：
- Ollama        http://127.0.0.1:11434/v1
- DeepSeek      https://api.deepseek.com/v1
- 其他任何兼容 /chat/completions 的服务
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from .base import LLMError, LLMResponse, Message


class OpenAICompatProvider:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        *,
        name: str = "openai-compat",
        timeout: int = 120,
        extra_body: dict | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.name = name
        self.timeout = timeout
        self.extra_body = extra_body or {}

    def chat(
        self,
        messages: list[Message],
        *,
        temperature: float = 0.7,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        url = f"{self.base_url}/chat/completions"
        payload: dict = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
            "stream": False,
        }
        if max_tokens:
            payload["max_tokens"] = max_tokens
        if self.extra_body:
            payload.update(self.extra_body)

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        request = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"), headers=headers
        )

        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise LLMError(f"HTTP {e.code}：{detail}") from e
        except urllib.error.URLError as e:
            raise LLMError(f"连接失败：{e.reason}") from e
        except TimeoutError as e:
            raise LLMError("请求超时") from e

        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"响应中没有 choices：{str(data)[:200]}")

        message = choices[0].get("message", {})
        return LLMResponse(
            text=message.get("content", "") or "",
            reasoning=message.get("reasoning_content", "") or "",
            model=data.get("model", self.model),
            tokens=data.get("usage", {}) or {},
            raw=data,
        )
