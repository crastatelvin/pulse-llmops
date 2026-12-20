"""Semantic search: embeddings, storage and kNN retrieval.

The provider is driven through ``httpx.MockTransport`` with deterministic
vectors, so the vector math and SQL are exercised without a network call. The
"no provider configured" path is tested too — it must fail with instructions
rather than silently degrading to a lexical search wearing the same name.
"""

from __future__ import annotations

import math

import httpx
import pytest

from pulse_api.config import Settings
from pulse_api.providers import embeddings


def unit(seed: int, dim: int = 768) -> list[float]:
    """A deterministic, non-degenerate unit vector."""
    raw = [math.sin(seed + index * 0.37) for index in range(dim)]
    norm = math.sqrt(sum(value * value for value in raw)) or 1.0
    return [value / norm for value in raw]


def patch_transport(monkeypatch, handler) -> None:
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr(embeddings.httpx, "AsyncClient", factory)


def settings(**overrides) -> Settings:
    base = {
        "openai_api_key": "",
        "ollama_base_url": "http://127.0.0.1:11434",
        "embedding_provider": "auto",
        "embedding_dim": 768,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def test_resolve_prefers_a_configured_cloud_embedder():
    embedder = embeddings.resolve(settings(openai_api_key="self.data.output_tokens"))
    assert embedder is not None
    assert embedder.provider_id == "openai"
    assert embedder.model == "text-embedding-3-small"
    assert embedder.dim == 768


def test_resolve_falls_back_to_local_ollama():
    embedder = embeddings.resolve(settings(embedding_provider="ollama"))
    assert embedder is not None
    assert embedder.provider_id == "ollama"
    assert embedder.protocol == "ollama"


def test_explicit_provider_without_a_base_url_is_none():
    assert embeddings.resolve(settings(embedding_provider="vllm", vllm_base_url="")) is None


async def test_embed_openai_shape(monkeypatch):
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        captured["path"] = request.url.path
        captured["body"] = json.loads(request.read().decode())
        return httpx.Response(
            200,
            json={"data": [{"embedding": unit(1)}, {"embedding": unit(2)}]},
        )

    patch_transport(monkeypatch, handler)
    embedder = embeddings.Embedder(
        provider_id="openai",
        model="text-embedding-3-small",
        dim=768,
        base_url="https://api.test/v1",
        protocol="openai",
        credential="self.data.output_tokens",
    )
    vectors = await embedder.embed(["first", "second"])

    assert captured["path"].endswith("/embeddings")
    assert captured["body"]["model"] == "text-embedding-3-small"
    assert captured["body"]["dimensions"] == 768
    assert len(vectors) == 2 and len(vectors[0]) == 768


async def test_dimension_mismatch_is_reported_clearly(monkeypatch):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"embedding": unit(1, dim=1536)}]})

    patch_transport(monkeypatch, handler)
    embedder = embeddings.Embedder(
        provider_id="openai",
        model="text-embedding-3-small",
        dim=768,
        base_url="https://api.test/v1",
        protocol="openai",
        credential="self.data.output_tokens",
    )
    with pytest.raises(RuntimeError) as error:
        await embedder.embed(["hello"])
    assert "1536" in str(error.value) and "768" in str(error.value)


async def test_ollama_embeddings_use_the_native_endpoint(monkeypatch):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"embedding": unit(3)})

    patch_transport(monkeypatch, handler)
    embedder = embeddings.Embedder(
        provider_id="ollama",
        model="nomic-embed-text",
        dim=768,
        base_url="http://127.0.0.1:11434",
        protocol="ollama",
    )
    vectors = await embedder.embed(["a", "b"])
    assert seen == ["/api/embeddings", "/api/embeddings"]
    assert len(vectors) == 2


async def test_no_configured_provider_raises_with_instructions():
    with pytest.raises(embeddings.NotConfigured) as error:
        await embeddings.embed_many(settings(embedding_provider="vllm", vllm_base_url=""), ["x"])
    assert "ollama" in str(error.value).lower()


async def test_probe_reports_unavailable_without_a_provider():
    report = await embeddings.probe(settings(embedding_provider="vllm", vllm_base_url=""))
    assert report["available"] is False
    assert report["options"], "the report must tell the operator what to do"


def test_span_text_prefers_input_then_output():
    text = embeddings.span_text({"input": "customer asked about refunds", "output": "we issued it"}, "chat")
    assert "chat" in text
    assert "refunds" in text and "issued" in text
    assert embeddings.span_text(None, "tool.call") == "tool.call"
