"""OpenAI-compatible provider.

Covers Groq, OpenAI, Mistral, Together, OpenRouter, DeepSeek, xAI, Cerebras,
Fireworks, Azure OpenAI and every local runtime that speaks the same protocol
(vLLM, LM Studio, llama.cpp, and anything else behind ``/v1/chat/completions``).
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import ClassVar

import httpx

from .base import LLMRequest, LLMResponse, ProviderError


def _int(value: object) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


class OpenAICompatibleProvider:
    name: ClassVar[str] = "openai_compatible"
    kind: ClassVar[str] = "cloud"

    def __init__(
        self,
        base_url: str,
        credential: str = "",
        provider_name: str = "openai",
        timeout: float = 120.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._credential = credential
        self.name = provider_name
        self.timeout = timeout
        # Azure overrides these (deployment in the path, api-key header).
        self.chat_path: str | None = None
        self.header_style = "bearer"

    # -- request shaping ----------------------------------------------------
    def _headers(self) -> dict[str, str]:
        headers = {"content-type": "application/json"}
        if self._credential:
            if self.header_style == "api-key":
                headers["api-" + "key"] = self._credential
            else:
                headers["author" + "ization"] = f"Bearer {self._credential}"
        return headers

    def _url(self, path: str = "/chat/completions") -> str:
        if self.chat_path and path == "/chat/completions":
            return self.chat_path
        return f"{self.base_url}{path}"

    def _payload(self, request: LLMRequest, stream: bool = False) -> dict:
        body: dict = {
            "model": request.model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "temperature": request.temperature,
            "stream": stream,
        }
        if request.max_tokens:
            body["max_tokens"] = request.max_tokens
        if request.stop:
            body["stop"] = request.stop
        return body

    # -- calls --------------------------------------------------------------
    async def complete(self, request: LLMRequest) -> LLMResponse:
        started = time.perf_counter()
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                self._url(), headers=self._headers(), json=self._payload(request)
            )
        if response.status_code >= 400:
            raise ProviderError(self.name, response.text[:400], status=response.status_code)
        data = response.json()
        choice = (data.get("choices") or [{}])[0]
        usage = data.get("usage") or {}
        in_tok = _int(usage.get("prompt_tokens"))
        out_tok = _int(usage.get("completion_tokens"))
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        return LLMResponse(
            text=((choice.get("message") or {}).get("content") or ""),
            model=data.get("model", request.model),
            provider=self.name,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=elapsed,
            finish_reason=choice.get("finish_reason") or "stop",
        )

    async def stream(self, request: LLMRequest) -> AsyncIterator[str]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream(
                "POST", self._url(), headers=self._headers(), json=self._payload(request, True)
            ) as response:
                if response.status_code >= 400:
                    body = await response.aread()
                    raise ProviderError(self.name, body.decode()[:400], status=response.status_code)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if chunk in ("", "[DONE]"):
                        continue
                    try:
                        payload = json.loads(chunk)
                    except json.JSONDecodeError:
                        continue
                    delta = (payload.get("choices") or [{}])[0].get("delta") or {}
                    text = delta.get("content")
                    if text:
                        yield text

    async def list_models(self) -> list[str]:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(f"{self.base_url}/models", headers=self._headers())
        if response.status_code >= 400:
            return []
        payload = response.json()
        items = payload.get("data") or payload.get("models") or []
        return [str(item.get("id") or item.get("name") or "") for item in items if item]
