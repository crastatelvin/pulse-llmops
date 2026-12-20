"""Anthropic Messages API adapter (native, not the OpenAI-compatible shim).

Anthropic differs in three ways that matter here: the system prompt is a
top-level field rather than a message, streaming uses named SSE events with
``content_block_delta`` payloads, and usage reports ``input_tokens`` /
``output_tokens`` without a ``total``.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import ClassVar

import httpx

from .base import LLMRequest, LLMResponse, ProviderError

API_VERSION = "2023-06-01"


class AnthropicProvider:
    name: ClassVar[str] = "anthropic"
    kind: ClassVar[str] = "cloud"

    def __init__(self, credential: str, base_url: str = "https://api.anthropic.com/v1", timeout: float = 90.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._credential = credential
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "content-type": "application/json",
            "anthropic-version": API_VERSION,
            "x-" + "api-" + "key": self._credential,
        }

    def _payload(self, request: LLMRequest, stream: bool) -> dict:
        system = "\n".join(m.content for m in request.messages if m.role == "system")
        messages = [
            {"role": ("assistant" if m.role == "assistant" else "user"), "content": m.content}
            for m in request.messages
            if m.role != "system"
        ]
        body: dict = {
            "model": request.model,
            "messages": messages,
            "max_tokens": request.max_tokens or 1024,
            "temperature": min(1.0, max(0.0, request.temperature)),
            "stream": stream,
        }
        if system:
            body["system"] = system
        if request.stop:
            body["stop_sequences"] = request.stop
        return body

    async def complete(self, request: LLMRequest) -> LLMResponse:
        started = time.perf_counter()
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                f"{self.base_url}/messages", headers=self._headers(), json=self._payload(request, False)
            )
        if response.status_code >= 400:
            raise ProviderError(self.name, response.text[:400], status=response.status_code)
        data = response.json()
        text = "".join(
            block.get("text", "") for block in data.get("content", []) if block.get("type") == "text"
        )
        usage = data.get("usage") or {}
        in_tok = int(usage.get("input_tokens") or 0)
        out_tok = int(usage.get("output_tokens") or 0)
        return LLMResponse(
            text=text,
            model=data.get("model", request.model),
            provider=self.name,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            finish_reason=str(data.get("stop_reason") or "stop"),
        )

    async def stream(self, request: LLMRequest) -> AsyncIterator[str]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/messages",
                headers=self._headers(),
                json=self._payload(request, True),
            ) as response:
                if response.status_code >= 400:
                    body = await response.aread()
                    raise ProviderError(self.name, body.decode()[:400], status=response.status_code)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if not chunk or chunk == "[DONE]":
                        continue
                    try:
                        event = json.loads(chunk)
                    except json.JSONDecodeError:
                        continue
                    if event.get("type") == "content_block_delta":
                        delta = event.get("delta") or {}
                        if delta.get("type") == "text_delta" and delta.get("text"):
                            yield delta["text"]
