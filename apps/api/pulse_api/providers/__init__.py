"""Provider registry: pick the best available provider, and say so honestly."""

from __future__ import annotations

from dataclasses import dataclass

from ..config import Settings
from .base import LLMRequest, LLMResponse, Provider, ProviderError
from .mock import MockProvider
from .openai_compat import anthropic_provider, groq_provider, openai_provider

__all__ = [
    "Provider",
    "LLMRequest",
    "LLMResponse",
    "ProviderError",
    "MockProvider",
    "get_provider",
    "get_judge_provider",
    "describe",
    "available",
]

_mock = MockProvider()


def _build(kind: str, settings: Settings) -> Provider | None:
    if kind == "mock":
        return _mock
    if kind == "groq" and settings.groq_api_key:
        return groq_provider(settings.groq_api_key)
    if kind == "openai" and settings.openai_api_key:
        return openai_provider(settings.openai_api_key, settings.openai_base_url)
    if kind == "anthropic" and settings.anthropic_api_key:
        return anthropic_provider(settings.anthropic_api_key)
    return None


def _auto(settings: Settings) -> tuple[Provider, str]:
    for kind, key in (
        ("groq", settings.groq_api_key),
        ("openai", settings.openai_api_key),
        ("anthropic", settings.anthropic_api_key),
    ):
        if key:
            provider = _build(kind, settings)
            if provider is not None:
                return provider, f"{kind} credentials found"
    return _mock, "no provider credentials present; using the deterministic mock provider"


@dataclass
class Resolution:
    provider: Provider
    reason: str
    mocked: bool


def resolve(settings: Settings, requested: str = "auto") -> Resolution:
    requested = (requested or "auto").lower()
    if requested != "auto":
        provider = _build(requested, settings)
        if provider is not None:
            return Resolution(provider, f"explicitly requested {requested}", requested == "mock")
        return Resolution(_mock, f"{requested} has no credentials; falling back to mock", True)
    provider, reason = _auto(settings)
    return Resolution(provider, reason, provider.name == "mock")


def get_provider(settings: Settings, requested: str | None = None) -> Provider:
    return resolve(settings, requested or settings.default_provider).provider


def get_judge_provider(settings: Settings) -> Provider:
    return resolve(settings, settings.judge_provider).provider


def describe(settings: Settings) -> dict:
    resolution = resolve(settings, settings.default_provider)
    return {
        "active": resolution.provider.name,
        "mocked": resolution.mocked,
        "reason": resolution.reason,
        "configured": {
            "groq": bool(settings.groq_api_key),
            "openai": bool(settings.openai_api_key),
            "anthropic": bool(settings.anthropic_api_key),
        },
    }


def available(settings: Settings) -> list[str]:
    kinds = ["mock"]
    if settings.groq_api_key:
        kinds.append("groq")
    if settings.openai_api_key:
        kinds.append("openai")
    if settings.anthropic_api_key:
        kinds.append("anthropic")
    return kinds
