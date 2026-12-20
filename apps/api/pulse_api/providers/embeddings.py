"""Embeddings for semantic span search.

The honest design: embeddings require an embedding model. When none is
configured the endpoint says so and names the options — it does not fall back to
a hash function and call it semantic.

Supported shapes:

* ``/v1/embeddings`` (OpenAI, Mistral, Together, vLLM, LM Studio, llama.cpp)
* ``/api/embeddings`` (Ollama native)

Dimension must match the ``span_embeddings`` column (default 768). 768-dim
options that exist today: ``nomic-embed-text`` on Ollama, or OpenAI's
``text-embedding-3-small`` with ``dimensions=768``.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from ..config import Settings
from .catalog import ProviderSpec
from .catalog import get as get_spec
from .registry import base_url_for, credential_for

log = logging.getLogger("pulse.embeddings")

EMBEDDING_CANDIDATES = ("openai", "ollama", "mistral", "together", "vllm", "lmstudio", "llamacpp", "custom")
DEFAULT_MODELS = {
    "openai": "text-embedding-3-small",
    "ollama": "nomic-embed-text",
    "mistral": "mistral-embed",
    "together": "BAAI/bge-large-en-v1.5",
    "vllm": "BAAI/bge-base-en-v1.5",
    "lmstudio": "nomic-embed-text-v1.5",
    "llamacpp": "nomic-embed-text-v1.5",
    "custom": "embed",
}


class NotConfigured(RuntimeError):
    """No embedding provider is available."""


@dataclass
class Embedder:
    provider_id: str
    model: str
    dim: int
    base_url: str
    protocol: str            # openai | ollama
    credential: str = ""

    def _headers(self) -> dict[str, str]:
        headers = {"content-type": "application/json"}
        if self.credential:
            headers["author" + "ization"] = f"Bearer {self.credential}"
        return headers

    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.provider_id,
            "model": self.model,
            "dim": self.dim,
            "base_url": self.base_url,
            "protocol": self.protocol,
        }

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if self.protocol == "ollama":
            return await self._embed_ollama(texts)
        return await self._embed_openai(texts)

    async def _embed_openai(self, texts: list[str]) -> list[list[float]]:
        payload: dict[str, Any] = {"model": self.model, "input": texts}
        # OpenAI's v3 models accept an explicit output dimension; others ignore it.
        if self.provider_id == "openai":
            payload["dimensions"] = self.dim
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{self.base_url}/embeddings", headers=self._headers(), json=payload
            )
        if response.status_code >= 400:
            raise RuntimeError(f"{self.provider_id} embeddings: HTTP {response.status_code} {response.text[:200]}")
        data = response.json()
        vectors = [item["embedding"] for item in data.get("data", [])]
        return [self._check(vector) for vector in vectors]

    async def _embed_ollama(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        async with httpx.AsyncClient(timeout=60.0) as client:
            for text in texts:
                response = await client.post(
                    f"{self.base_url}/api/embeddings",
                    headers=self._headers(),
                    json={"model": self.model, "prompt": text},
                )
                if response.status_code >= 400:
                    raise RuntimeError(
                        f"ollama embeddings: HTTP {response.status_code} {response.text[:200]}"
                    )
                out.append(self._check(response.json().get("embedding") or []))
        return out

    def _check(self, vector: list[float]) -> list[float]:
        if len(vector) != self.dim:
            raise RuntimeError(
                f"{self.provider_id}/{self.model} returned {len(vector)} dimensions, "
                f"but span_embeddings is vector({self.dim}). Choose a {self.dim}-dim model "
                f"or change PULSE_EMBEDDING_DIM and the column together."
            )
        return [float(value) for value in vector]


def resolve(settings: Settings) -> Embedder | None:
    """Find a usable embedder, honouring PULSE_EMBEDDING_PROVIDER when set."""
    requested = (settings.embedding_provider or "auto").lower()
    candidates = EMBEDDING_CANDIDATES if requested == "auto" else (requested,)

    for provider_id in candidates:
        spec: ProviderSpec | None = get_spec(provider_id)
        if spec is None:
            continue
        base = base_url_for(spec, settings)
        if not base:
            continue
        credential = credential_for(spec, settings)
        if spec.kind == "cloud" and not credential:
            continue
        # A local runtime is only usable when its base URL was set explicitly —
        # except Ollama, whose port is the convention. Otherwise we would claim a
        # vLLM server exists at :8000 and every search would fail at request time.
        explicit = bool(str(getattr(settings, f"{provider_id}_base_url", "") or ""))
        if spec.kind == "local" and provider_id != "ollama" and not explicit:
            continue
        model = settings.embedding_model or DEFAULT_MODELS.get(provider_id, "embed")
        return Embedder(
            provider_id=provider_id,
            model=model,
            dim=settings.embedding_dim,
            base_url=base,
            protocol="ollama" if spec.protocol == "ollama" else "openai",
            credential=credential,
        )
    return None


OPTIONS = [
    "ollama pull nomic-embed-text   (768 dims, no credential)",
    "set PULSE_OPENAI_API_KEY to use text-embedding-3-small at 768 dims",
    "point PULSE_VLLM_BASE_URL / PULSE_LMSTUDIO_BASE_URL at a server exposing /v1/embeddings",
]


async def probe(settings: Settings) -> dict[str, Any]:
    """Report availability and, when possible, its real output dimension."""
    embedder = resolve(settings)
    if embedder is None:
        return {
            "available": False,
            "reason": "no embedding provider configured",
            "options": OPTIONS,
        }
    try:
        vector = (await embedder.embed(["dimension probe"]))[0]
        return {"available": True, **embedder.describe(), "observed_dim": len(vector), "options": OPTIONS}
    except Exception as exc:
        return {
            "available": False,
            "reason": f"{embedder.provider_id} is configured but not answering: {str(exc)[:200]}",
            **embedder.describe(),
            "options": OPTIONS,
        }


def span_text(payload: dict[str, Any] | None, name: str = "") -> str:
    """The text we embed for a span: what was asked and what came back."""
    parts = [name]
    if payload:
        for key in ("input", "output"):
            value = payload.get(key)
            if value:
                parts.append(value if isinstance(value, str) else str(value))
    text = "\n".join(parts).strip()
    return text[:4000]


async def embed_many(settings: Settings, texts: list[str]) -> list[list[float]]:
    embedder = resolve(settings)
    if embedder is None:
        raise NotConfigured(
            "No embedding provider is configured. One of: " + "; ".join(OPTIONS)
        )
    results: list[list[float]] = []
    # Small batches keep a single request cheap and avoid provider limits.
    for index in range(0, len(texts), 16):
        chunk = texts[index : index + 16]
        results.extend(await embedder.embed(chunk))
        if index + 16 < len(texts):
            await asyncio.sleep(0)
    return results
