"""Provider package: one import surface for the rest of the application."""

from __future__ import annotations

from .base import LLMMessage, LLMRequest, LLMResponse, Provider, ProviderError, build_request
from .catalog import PROVIDERS, ProviderSpec
from .catalog import get as get_spec
from .mock import MockProvider
from .registry import (
    Resolution,
    catalog,
    clear_cache,
    describe,
    discover_models,
    get_judge_provider,
    get_provider,
    probe,
    resolve,
)

__all__ = [
    "build_request",
    "LLMMessage",
    "LLMRequest",
    "LLMResponse",
    "Provider",
    "ProviderError",
    "ProviderSpec",
    "PROVIDERS",
    "Resolution",
    "MockProvider",
    "catalog",
    "clear_cache",
    "describe",
    "discover_models",
    "get_judge_provider",
    "get_provider",
    "get_spec",
    "probe",
    "resolve",
]
