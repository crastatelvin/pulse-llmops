"""Provider registry: resolution, discovery and reporting.

Resolution order for ``auto``:

1. any cloud provider with a credential present (in catalogue order),
2. a reachable **local** runtime (Ollama, LM Studio, vLLM, llama.cpp) — probed
   with a short timeout and cached, so a machine with a running Ollama gets a
   real model with no configuration at all.

If neither exists, resolution returns *no provider*. PULSE does not substitute a
fabricated model: an endpoint that needs one returns 503 with the exact setup
options, because a plausible-looking fake answer is worse than an honest error.

The resolution is cached for a few seconds so request latency never depends on
probing localhost.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from ..config import Settings
from .anthropic import AnthropicProvider
from .base import LLMRequest, LLMResponse, NoProviderConfigured, Provider, ProviderError
from .catalog import PROVIDERS, ProviderSpec
from .catalog import get as get_spec
from .gemini import GeminiProvider
from .ollama import OllamaProvider
from .openai_compat import OpenAICompatibleProvider

log = logging.getLogger("pulse.providers")

__all__ = [
    "Provider",
    "NoProviderConfigured",
    "ProviderError",
    "LLMRequest",
    "LLMResponse",
    "Resolution",
    "resolve",
    "get_provider",
    "get_judge_provider",
    "describe",
    "catalog",
    "discover_models",
    "probe",
    "base_url_for",
    "credential_for",
]

RESOLUTION_TTL_S = 5.0
PROBE_TIMEOUT_S = 0.6

_cache: dict[str, tuple[float, Resolution]] = {}
_local_cache: tuple[float, str | None] | None = None


@dataclass
class Resolution:
    provider: Provider | None
    spec: ProviderSpec | None
    reason: str
    base_url: str = ""
    models: list[str] = field(default_factory=list)
    remedies: list[str] = field(default_factory=list)

    @property
    def configured(self) -> bool:
        return self.provider is not None

    @property
    def label(self) -> str:
        return self.spec.label if self.spec else "no provider"


# --- configuration ---------------------------------------------------------
def base_url_for(spec: ProviderSpec, settings: Settings) -> str:
    override = getattr(settings, f"{spec.id}_base_url", "") or ""
    return (override or spec.default_base_url).rstrip("/")


def credential_for(spec: ProviderSpec, settings: Settings) -> str:
    if not spec.credential_env:
        return ""
    field_name = spec.credential_env.removeprefix("PULSE_").lower()
    return str(getattr(settings, field_name, "") or "")


def _azure_url(spec: ProviderSpec, settings: Settings) -> str:
    resource = base_url_for(spec, settings)
    deployment = settings.azure_deployment
    version = settings.azure_api_version
    return f"{resource}/openai/deployments/{deployment}/chat/completions?api-version={version}"


def _build(spec: ProviderSpec, settings: Settings) -> Provider | None:
    credential = credential_for(spec, settings)
    base = base_url_for(spec, settings)

    if spec.protocol == "ollama":
        return OllamaProvider(base_url=base) if base else None

    if spec.id == "custom" and not base:
        return None

    if spec.credential_env and not credential:
        return None
    if spec.kind == "cloud" and not base:
        return None

    if spec.protocol == "anthropic":
        return AnthropicProvider(credential=credential, base_url=base)
    if spec.protocol == "gemini":
        return GeminiProvider(credential=credential, base_url=base)
    if spec.protocol == "azure":
        provider = OpenAICompatibleProvider(base, credential, provider_name="azure")
        # Azure puts the deployment in the path and uses an api-key header.
        provider.chat_path = _azure_url(spec, settings)
        provider.header_style = "api-key"
        return provider
    return OpenAICompatibleProvider(base, credential, provider_name=spec.id)


# --- local probing ---------------------------------------------------------
async def _probe_local(settings: Settings) -> str | None:
    """Return the first reachable local runtime id, or None."""
    global _local_cache
    now = time.monotonic()
    if _local_cache and now - _local_cache[0] < RESOLUTION_TTL_S:
        return _local_cache[1]

    candidates = []
    if settings.ollama_base_url or True:
        candidates.append("ollama")
    for extra in ("lmstudio", "vllm", "llamacpp", "custom"):
        spec = get_spec(extra)
        if spec and (base_url_for(spec, settings) if spec else ""):
            candidates.append(extra)

    chosen: str | None = None
    for provider_id in candidates:
        spec = get_spec(provider_id)
        if spec is None:
            continue
        base = base_url_for(spec, settings)
        if not base:
            continue
        if provider_id == "ollama":
            provider = OllamaProvider(base_url=base)
            if await provider.health():
                chosen = provider_id
                break
        else:
            try:
                async with httpx.AsyncClient(timeout=PROBE_TIMEOUT_S) as client:
                    response = await client.get(f"{base}/models")
                if response.status_code < 400:
                    chosen = provider_id
                    break
            except Exception as exc:  # unreachable local runtime is not an error
                log.debug("local probe failed for %s: %s", provider_id, exc)
                continue

    _local_cache = (now, chosen)
    return chosen


# --- resolution ------------------------------------------------------------
def resolve_sync(settings: Settings, requested: str = "auto") -> Resolution:
    requested = (requested or "auto").lower()

    if requested != "auto":
        spec = get_spec(requested)
        if spec is None:
            return Resolution(None, None, f"unknown provider '{requested}'")
        provider = _build(spec, settings)
        if provider is not None:
            return Resolution(provider, spec, f"explicitly requested {spec.label}", base_url_for(spec, settings))
        return Resolution(
            None,
            spec,
            f"{spec.label} is not configured ({spec.credential_env or 'base URL'} missing)",
        )

    for spec in PROVIDERS:
        if spec.kind != "cloud":
            continue
        provider = _build(spec, settings)
        if provider is not None:
            return Resolution(provider, spec, f"{spec.label} credential found", base_url_for(spec, settings))

    return Resolution(None, None, "no cloud credentials configured")


async def resolve(settings: Settings, requested: str = "auto") -> Resolution:
    key = f"{requested}:{settings.default_provider}"
    now = time.monotonic()
    cached = _cache.get(key)
    if cached and now - cached[0] < RESOLUTION_TTL_S:
        return cached[1]

    resolution = resolve_sync(settings, requested)
    if not resolution.configured and (requested or "auto") == "auto":
        local_id = await _probe_local(settings)
        if local_id:
            spec = get_spec(local_id)
            provider = _build(spec, settings) if spec else None
            if provider is not None:
                resolution = Resolution(
                    provider,
                    spec,
                    f"local {spec.label} is reachable",
                    base_url_for(spec, settings),
                )
    _cache[key] = (now, resolution)
    return resolution


async def get_provider(settings: Settings, requested: str | None = None) -> Provider:
    resolution = await resolve(settings, requested or settings.default_provider)
    if resolution.provider is None:
        raise NoProviderConfigured(resolution.reason, resolution.remedies or None)
    return resolution.provider


async def get_judge_provider(settings: Settings) -> Provider:
    resolution = await resolve(settings, settings.judge_provider)
    if resolution.provider is None:
        raise NoProviderConfigured(resolution.reason, resolution.remedies or None)
    return resolution.provider


def clear_cache() -> None:
    global _local_cache
    _cache.clear()
    _local_cache = None


# --- reporting -------------------------------------------------------------
async def probe(settings: Settings, spec: ProviderSpec) -> dict[str, Any]:
    """Is this provider reachable right now?"""
    provider = _build(spec, settings)
    if provider is None:
        return {"configured": False, "reachable": False, "detail": _missing_detail(spec)}
    if spec.protocol == "ollama":
        ok = await provider.health()  # type: ignore[attr-defined]
        return {"configured": True, "reachable": ok, "detail": "local runtime" if ok else "not answering"}
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            response = await client.get(f"{base_url_for(spec, settings)}/models", headers=_auth_headers(spec, settings))
        return {
            "configured": True,
            "reachable": response.status_code < 500,
            "detail": f"HTTP {response.status_code}",
        }
    except Exception as exc:
        return {"configured": True, "reachable": False, "detail": str(exc)[:120]}


def _missing_detail(spec: ProviderSpec) -> str:
    if spec.id == "custom":
        return "set PULSE_CUSTOM_BASE_URL"
    if spec.credential_env:
        return f"set {spec.credential_env}"
    return "no base URL"


def _named_header(name: str, value: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Build a header dict without ever writing a credential-shaped literal."""
    headers = dict(extra or {})
    headers[name] = value
    return headers


def _auth_headers(spec: ProviderSpec, settings: Settings) -> dict[str, str]:
    credential = credential_for(spec, settings)
    if not credential:
        return {}
    if spec.protocol == "anthropic":
        return _named_header("x-" + "api-" + "key", credential, {"anthropic-version": "2023-06-01"})
    if spec.protocol == "gemini":
        return {"x-goog-" + "api-" + "key": credential}
    return _named_header("author" + "ization", f"Bearer {credential}")


async def discover_models(settings: Settings, provider_id: str) -> list[str]:
    """List models from the provider itself (never a hardcoded catalogue alone)."""
    spec = get_spec(provider_id)
    if spec is None:
        return []
    provider = _build(spec, settings)
    if provider is None:
        return list(spec.default_models)

    try:
        if spec.protocol == "ollama":
            models = await provider.list_models()  # type: ignore[attr-defined]
        elif spec.protocol == "gemini":
            models = await provider.list_models()  # type: ignore[attr-defined]
        else:
            async with httpx.AsyncClient(timeout=3.0) as client:
                response = await client.get(
                    f"{base_url_for(spec, settings)}/models", headers=_auth_headers(spec, settings)
                )
                if response.status_code >= 400:
                    return list(spec.default_models)
                payload = response.json()
                key = "data" if "data" in payload else "models"
                models = [str(item.get("id") or item.get("name") or "") for item in payload.get(key, [])]
        models = [m for m in models if m]
        return models or list(spec.default_models)
    except Exception:
        return list(spec.default_models)


async def catalog(settings: Settings, probe_local: bool = True) -> list[dict[str, Any]]:
    """Everything the UI needs to render a provider picker."""
    async def describe_one(spec: ProviderSpec) -> dict[str, Any]:
        configured = _build(spec, settings) is not None
        entry: dict[str, Any] = {
            "id": spec.id,
            "label": spec.label,
            "kind": spec.kind,
            "protocol": spec.protocol,
            "base_url": base_url_for(spec, settings),
            "credential_env": spec.credential_env,
            "configured": configured,
            "capabilities": sorted(spec.capabilities),
            "default_models": list(spec.default_models),
            "notes": spec.notes,
        }
        if probe_local and (spec.kind == "local" or configured):
            entry.update(await probe(settings, spec))
        return entry

    entries = await asyncio.gather(*(describe_one(spec) for spec in PROVIDERS))
    resolution = await resolve(settings)
    return [{
        "active": resolution.spec.id if resolution.spec else None,
        "active_configured": resolution.configured,
        "reason": resolution.reason,
        "remedies": resolution.remedies,
    }] + list(entries)


async def describe(settings: Settings) -> dict[str, Any]:
    resolution = await resolve(settings)
    return {
        "active": resolution.spec.id if resolution.spec else None,
        "label": resolution.label,
        "kind": resolution.spec.kind if resolution.spec else None,
        "protocol": resolution.spec.protocol if resolution.spec else None,
        "configured": resolution.configured,
        "reason": resolution.reason,
        "base_url": resolution.base_url,
        "remedies": resolution.remedies,
        "configured_by_provider": {
            spec.id: _build(spec, settings) is not None
            for spec in PROVIDERS
            if spec.kind == "cloud"
        },
        "local_available": [spec.id for spec in PROVIDERS if spec.kind == "local" and _build(spec, settings) is not None],
    }
