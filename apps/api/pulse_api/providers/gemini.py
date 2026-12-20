"""Google Gemini adapter (native ``generateContent``).

Gemini differs from OpenAI: contents are ``{role, parts[]}`` with the assistant
role named ``model``, the system prompt is ``systemInstruction``, and streaming
is ``:streamGenerateContent?alt=sse``.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import ClassVar

import httpx

from .base import LLMRequest, LLMResponse, ProviderError


class GeminiProvider:
    name: ClassVar[str] = "google"
    kind: ClassVar[str] = "cloud"

    def __init__(
        self,
        credential: str,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout: float = 90.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._credential = credential
        self.timeout = timeout

    def _payload(self, request: LLMRequest) -> dict:
        system = "\n".join(m.content for m in request.messages if m.role == "system")
        contents = [
            {
                "role": "model" if m.role == "assistant" else "user",
                "parts": [{"text": m.content}],
            }
            for m in request.messages
            if m.role != "system"
        ]
        body: dict = {
            "contents": contents,
            "generationConfig": {"temperature": max(0.0, min(2.0, request.temperature))},
        }
        if request.max_tokens:
            body["generationConfig"]["maxOutputTokens"] = request.max_tokens
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if request.stop:
            body["generationConfig"]["stopSequences"] = request.stop
        return body

    def _url(self, model: str, method: str) -> str:
        name = model if model.startswith("models/") else f"models/{model}"
        return f"{self.base_url}/{name}:{method}"

    @staticmethod
    def _text_from(candidate: dict) -> str:
        parts = ((candidate.get("content") or {}).get("parts") or [])
        return "".join(part.get("text", "") for part in parts if isinstance(part, dict))

    async def complete(self, request: LLMRequest) -> LLMResponse:
        started = time.perf_counter()
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                self._url(request.model, "generateContent"),
                params={"key": self._credential},
                json=self._payload(request),
            )
        if response.status_code >= 400:
            raise ProviderError(self.name, response.text[:400], status=response.status_code)
        data = response.json()
        candidate = (data.get("candidates") or [{}])[0]
        usage = data.get("usageMetadata") or {}
        in_tok = int(usage.get("promptTokenCount") or 0)
        out_tok = int(usage.get("candidatesTokenCount") or 0)
        return LLMResponse(
            text=self._text_from(candidate),
            model=data.get("modelVersion", request.model),
            provider=self.name,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            finish_reason=str(candidate.get("finishReason") or "stop").lower(),
        )

    async def stream(self, request: LLMRequest) -> AsyncIterator[str]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream(
                "POST",
                self._url(request.model, "streamGenerateContent"),
                params={"key": self._credential, "alt": "sse"},
                json=self._payload(request),
            ) as response:
                if response.status_code >= 400:
                    body = await response.aread()
                    raise ProviderError(self.name, body.decode()[:400], status=response.status_code)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if not chunk:
                        continue
                    try:
                        event = json.loads(chunk)
                    except json.JSONDecodeError:
                        continue
                    for candidate in event.get("candidates") or []:
                        text = self._text_from(candidate)
                        if text:
                            yield text

    async def list_models(self) -> list[str]:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(f"{self.base_url}/models", params={"key": self._credential})
        if response.status_code >= 400:
            return []
        names = []
        for model in response.json().get("models", []):
            methods = model.get("supportedGenerationMethods") or []
            if "generateContent" in methods:
                names.append(str(model.get("name", "")).removeprefix("models/"))
        return names
