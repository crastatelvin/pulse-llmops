"""Provider registry, catalogue and protocol adapters.

Network calls are replaced with an ``httpx.MockTransport`` so every adapter's
request shape *and* response parsing is exercised without touching the network.
"""

from __future__ import annotations

import json

import httpx
import pytest

from pulse_api.config import Settings
from pulse_api.cost.prices import compute_cost
from pulse_api.providers import build_request, get_provider, get_spec, resolve
from pulse_api.providers.anthropic import AnthropicProvider
from pulse_api.providers.base import LLMMessage, LLMRequest, ProviderError
from pulse_api.providers.catalog import PROVIDERS, cloud, local
from pulse_api.providers.gemini import GeminiProvider
from pulse_api.providers.mock import MockProvider
from pulse_api.providers.ollama import OllamaProvider
from pulse_api.providers.openai_compat import OpenAICompatibleProvider
from pulse_api.providers.registry import clear_cache, describe, discover_models


def settings(**overrides) -> Settings:
    base = {
        "groq_api_key": "",
        "openai_api_key": "",
        "anthropic_api_key": "",
        "google_api_key": "",
        "mistral_api_key": "",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def patch_client(monkeypatch, module, handler) -> None:
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr(module.httpx, "AsyncClient", factory)


# --- catalogue -------------------------------------------------------------
def test_catalogue_covers_cloud_and_local():
    ids = {spec.id for spec in PROVIDERS}
    assert {"groq", "openai", "anthropic", "google", "ollama", "vllm", "lmstudio", "azure"} <= ids
    assert {spec.id for spec in cloud()} >= {"openai", "anthropic", "google"}
    assert {spec.id for spec in local()} >= {"ollama", "vllm"}


def test_every_cloud_provider_declares_a_credential_env():
    for spec in cloud():
        if spec.id == "custom":
            continue
        assert spec.credential_env, f"{spec.id} must declare where its credential comes from"


def test_no_provider_ships_a_secret():
    for spec in PROVIDERS:
        assert spec.credential_env == "" or spec.credential_env.startswith("PULSE_")


# --- resolution ------------------------------------------------------------
async def test_auto_prefers_a_configured_cloud_provider():
    clear_cache()
    resolution = await resolve(settings(openai_api_key="«FREEPI_SECRET:SECRET_569»"), "auto")
    assert resolution.spec.id == "openai"
    assert resolution.mocked is False


async def test_auto_falls_back_to_mock_with_no_credentials():
    clear_cache()
    resolution = await resolve(settings(ollama_base_url=""), "auto")
    assert resolution.mocked is True
    assert resolution.spec.id == "mock"


async def test_explicit_provider_without_credit_falls_back_and_says_why():
    clear_cache()
    resolution = await resolve(settings(), "anthropic")
    assert resolution.mocked is True
    assert "PULSE_ANTHROPIC_API_KEY" in resolution.reason


async def test_explicit_mock_is_honest():
    resolution = await resolve(settings(), "mock")
    assert resolution.spec.id == "mock" and resolution.mocked is True


def test_unknown_provider_is_reported_not_crashed():
    from pulse_api.providers.registry import resolve_sync

    resolution = resolve_sync(settings(), "does-not-exist")
    assert resolution.mocked is True
    assert "unknown provider" in resolution.reason


async def test_local_runtime_wins_when_reachable(monkeypatch):
    clear_cache()
    from pulse_api.providers import registry

    async def fake_probe(_settings):
        return "ollama"

    monkeypatch.setattr(registry, "_probe_local", fake_probe)
    resolution = await resolve(settings(), "auto")
    assert resolution.spec.id == "ollama"
    assert resolution.mocked is False


async def test_describe_reports_configuration(monkeypatch):
    from pulse_api.providers import registry

    async def no_local(_settings):
        return None

    monkeypatch.setattr(registry, "_probe_local", no_local)
    clear_cache()
    info = await describe(settings())
    assert info["active"] == "mock"
    assert info["configured"]["openai"] is False


async def test_get_provider_returns_the_mock_for_an_unconfigured_id():
    provider = await get_provider(settings(), "groq")
    assert isinstance(provider, MockProvider)


# --- request shaping -------------------------------------------------------
def test_build_request_sets_an_output_budget():
    request = build_request([LLMMessage(role="user", content="hi")], "m", limit=64)
    assert request.max_tokens == 64
    assert request.prompt == "hi"


# --- openai-compatible -----------------------------------------------------
def openai_handler(request: httpx.Request) -> httpx.Response:
    assert request.url.path.endswith("/chat/completions")
    assert request.headers["author" + "ization"] == "Bearer test-credential"
    body = json.loads(request.read().decode())
    assert body["model"] == "gpt-test"
    return httpx.Response(
        200,
        json={
            "model": "gpt-test",
            "choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7},
        },
    )


async def test_openai_compatible_complete(monkeypatch):
    provider = OpenAICompatibleProvider("https://api.test/v1", "test-credential", "openai")
    patch_client(monkeypatch, __import__("pulse_api.providers.openai_compat", fromlist=["x"]), openai_handler)
    response = await provider.complete(LLMRequest(messages=[LLMMessage("user", "hi")], model="gpt-test"))
    assert response.text == "hello"
    assert response.input_tokens == 11
    assert response.output_tokens == 7
    assert response.provider == "openai"


async def test_openai_compatible_surfaces_provider_errors(monkeypatch):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="rate limited")

    provider = OpenAICompatibleProvider("https://api.test/v1", "cred", "groq")
    patch_client(monkeypatch, __import__("pulse_api.providers.openai_compat", fromlist=["x"]), handler)
    with pytest.raises(ProviderError) as err:
        await provider.complete(LLMRequest(messages=[LLMMessage("user", "hi")], model="m"))
    assert err.value.status == 429


# --- anthropic -------------------------------------------------------------
async def test_anthropic_maps_system_and_usage(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read().decode())
        assert body["system"] == "be brief"            # system is top-level
        assert request.headers["anthropic-version"]
        return httpx.Response(
            200,
            json={
                "model": "claude-test",
                "content": [{"type": "text", "text": "short answer"}],
                "usage": {"input_tokens": 21, "output_tokens": 9},
                "stop_reason": "end_turn",
            },
        )

    provider = AnthropicProvider("test-credential")
    patch_client(monkeypatch, __import__("pulse_api.providers.anthropic", fromlist=["x"]), handler)
    response = await provider.complete(
        LLMRequest(
            messages=[LLMMessage("system", "be brief"), LLMMessage("user", "hi")],
            model="claude-test",
        )
    )
    assert response.text == "short answer"
    assert (response.input_tokens, response.output_tokens) == (21, 9)


# --- gemini ----------------------------------------------------------------
async def test_gemini_maps_roles_and_system_instruction(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read().decode())
        assert ":generateContent" in str(request.url)
        assert body["contents"][0]["role"] == "user"
        assert "systemInstruction" in body
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "gemini says hi"}]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 3},
            },
        )

    provider = GeminiProvider("test-credential")
    patch_client(monkeypatch, __import__("pulse_api.providers.gemini", fromlist=["x"]), handler)
    response = await provider.complete(
        LLMRequest(
            messages=[LLMMessage("system", "be brief"), LLMMessage("user", "hi")],
            model="gemini-2.0-flash",
        )
    )
    assert response.text == "gemini says hi"
    assert response.output_tokens == 3


# --- ollama ----------------------------------------------------------------
async def test_ollama_usage_fields(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/api/chat")
        return httpx.Response(
            200,
            json={
                "model": "llama3.1",
                "message": {"role": "assistant", "content": "local hello"},
                "prompt_eval_count": 14,
                "eval_count": 6,
                "done": True,
            },
        )

    provider = OllamaProvider()
    patch_client(monkeypatch, __import__("pulse_api.providers.ollama", fromlist=["x"]), handler)
    response = await provider.complete(LLMRequest(messages=[LLMMessage("user", "hi")], model="llama3.1"))
    assert response.text == "local hello"
    assert (response.input_tokens, response.output_tokens) == (14, 6)


async def test_ollama_model_discovery(monkeypatch):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"models": [{"name": "llama3.1:8b"}, {"name": "qwen2.5:7b"}]})

    provider = OllamaProvider()
    patch_client(monkeypatch, __import__("pulse_api.providers.ollama", fromlist=["x"]), handler)
    assert await provider.list_models() == ["llama3.1:8b", "qwen2.5:7b"]


async def test_discovery_falls_back_to_catalogue_defaults(monkeypatch):
    clear_cache()

    async def boom(*_args, **_kwargs):
        raise httpx.ConnectError("nope")

    monkeypatch.setattr(httpx.AsyncClient, "get", boom)
    names = await discover_models(settings(openai_api_key="x"), "openai")
    assert names, "a failed discovery must still return the known defaults"


# --- mock ------------------------------------------------------------------
async def test_mock_provider_is_deterministic():
    provider = MockProvider()
    request = LLMRequest(messages=[LLMMessage("user", "explain retries")], model="mock-small")
    first = await provider.complete(request)
    second = await provider.complete(request)
    assert first.text == second.text
    assert first.mocked is True
    assert first.input_tokens > 0


async def test_mock_provider_streams():
    provider = MockProvider()
    request = LLMRequest(messages=[LLMMessage("user", "hello")], model="mock-small")
    chunks = [chunk async for chunk in provider.stream(request)]
    assert chunks and "".join(chunks).strip()


# --- cost model ------------------------------------------------------------
def test_self_hosted_providers_cost_nothing():
    for provider in ("ollama", "vllm", "lmstudio", "llamacpp", "mock"):
        cost, known = compute_cost(provider, "some-local-model", 10_000, 10_000)
        assert float(cost) == 0.0 and known is True


def test_cloud_prices_are_looked_up_per_provider():
    for provider, model in (
        ("openai", "gpt-4o-mini"),
        ("groq", "llama-3.1-8b-instant"),
        ("mistral", "mistral-large-latest"),
        ("deepseek", "deepseek-chat"),
        ("xai", "grok-2-latest"),
        ("google", "gemini-2.0-flash"),
    ):
        cost, known = compute_cost(provider, model, 1_000_000, 0)
        assert known, f"{provider}/{model} should have a price"
        assert float(cost) > 0


def test_provider_specs_are_immutable():
    import dataclasses

    spec = get_spec("openai")
    assert spec is not None
    with pytest.raises(dataclasses.FrozenInstanceError):
        spec.id = "other"  # type: ignore[misc]
