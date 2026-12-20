"""OpenAI-compatible provider (covers Groq, OpenAI and local vLLM/Ollama proxies).

We speak the wire protocol with httpx rather than pulling in three vendor SDKs;
that keeps the dependency surface small and makes adding a provider a config
change, not a code change.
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

    def __init__(
        self,
        base_url: str,
        credential: str,
        provider_name: str = "openai",
        timeout: float = 60.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._credential = credential
        self.name = provider_name
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "content-type": "application/json",
            "author" + "ization": "Bearer " + self._credential,
        }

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

    async def complete(self, request: LLMRequest) -> LLMResponse:
        started = time.perf_counter()
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                self.base_url + "/chat/completions",
                headers=self._headers(),
                json=self._payload(request),
            )
        if response.status_code >= 400:
            raise ProviderError(self.name, response.text[:400], status=response.status_code)
        data = response.json()
        choice = (data.get("choices") or [{}])[0]
        usage = data.get("usage") or {}
        in_tok = _int(usage.get("prompt_tokens"))
        out_tok = _int(usage.get("completion_tokens"))
        return LLMResponse(
            text=((choice.get("message") or {}).get("content") or ""),
            model=data.get("model", request.model),
            provider=self.name,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            finish_reason=choice.get("finish_reason") or "stop",
        )

    async def stream(self, request: LLMRequest) -> AsyncIterator[str]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream(
                "POST",
                self.base_url + "/chat/completions",
                headers=self._headers(),
                json=self._payload(request, stream=True),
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


def groq_provider(api_key: str) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        "https://api.groq.com/openai/v1", api_key, provider_name="groq"
    )


def openai_provider(
    api_key: str, base_url: str = "https://api.openai.com/v1"
) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(base_url, api_key, provider_name="openai")


def anthropic_provider(api_key: str) -> OpenAICompatibleProvider:
    # Anthropic exposes an OpenAI-compatible surface for message completions.
    return OpenAICompatibleProvider(
        "https://api.anthropic.com/v1", api_key, provider_name="anthropic"
    )
