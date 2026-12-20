"""Ollama adapter (native ``/api/chat``).

Ollama streams newline-delimited JSON rather than SSE, and reports token counts
as ``prompt_eval_count`` / ``eval_count``. It needs no credential, so PULSE can
use a local model with zero configuration — this is what makes the product
useful before anyone signs up for a cloud API.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import ClassVar

import httpx

from .base import LLMRequest, LLMResponse, ProviderError


class OllamaProvider:
    name: ClassVar[str] = "ollama"
    kind: ClassVar[str] = "local"

    def __init__(self, base_url: str = "http://127.0.0.1:11434", timeout: float = 180.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _payload(self, request: LLMRequest, stream: bool) -> dict:
        options: dict = {"temperature": request.temperature}
        if request.max_tokens:
            options["num_predict"] = request.max_tokens
        body: dict = {
            "model": request.model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "stream": stream,
            "options": options,
        }
        if request.stop:
            body["options"]["stop"] = request.stop
        return body

    async def complete(self, request: LLMRequest) -> LLMResponse:
        started = time.perf_counter()
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                f"{self.base_url}/api/chat", json=self._payload(request, False)
            )
        if response.status_code >= 400:
            raise ProviderError(self.name, response.text[:400], status=response.status_code)
        data = response.json()
        in_tok = int(data.get("prompt_eval_count") or 0)
        out_tok = int(data.get("eval_count") or 0)
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        return LLMResponse(
            text=((data.get("message") or {}).get("content") or ""),
            model=data.get("model", request.model),
            provider=self.name,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=elapsed,
            finish_reason="stop" if data.get("done") else "length",
        )

    async def stream(self, request: LLMRequest) -> AsyncIterator[str]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream(
                "POST", f"{self.base_url}/api/chat", json=self._payload(request, True)
            ) as response:
                if response.status_code >= 400:
                    body = await response.aread()
                    raise ProviderError(self.name, body.decode()[:400], status=response.status_code)
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    text = (event.get("message") or {}).get("content")
                    if text:
                        yield text
                    if event.get("done"):
                        return

    async def list_models(self) -> list[str]:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(f"{self.base_url}/api/tags")
        if response.status_code >= 400:
            return []
        return [str(m.get("name", "")) for m in response.json().get("models", []) if m.get("name")]

    async def health(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                response = await client.get(f"{self.base_url}/api/version")
            return response.status_code < 400
        except Exception:
            return False
