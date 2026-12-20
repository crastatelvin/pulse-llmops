"""Integrations: instrument an OpenAI-compatible client without changing your code."""

from __future__ import annotations

import functools
from typing import Any

from . import Span

__all__ = ["wrap_callable", "wrap_openai"]

_PROVIDER_BY_HOST = {
    "api.openai.com": "openai",
    "api.groq.com": "groq",
    "api.mistral.ai": "mistral",
    "api.together.xyz": "together",
    "openrouter.ai": "openrouter",
    "api.deepseek.com": "deepseek",
    "api.x.ai": "xai",
    "api.cerebras.ai": "cerebras",
    "api.fireworks.ai": "fireworks",
    "generativelanguage.googleapis.com": "google",
    "api.anthropic.com": "anthropic",
    "127.0.0.1": "local",
    "localhost": "local",
}


def _guess_provider(client: Any) -> str | None:
    try:
        base = str(getattr(client, "base_url", "") or "")
        for host, provider in _PROVIDER_BY_HOST.items():
            if host in base:
                return provider
    except Exception:
        pass
    return None


def _content_of(response: Any) -> Any:
    try:
        choice = response.choices[0]
        message = getattr(choice, "message", None)
        if message is not None:
            return getattr(message, "content", None)
        return getattr(choice, "text", None)
    except Exception:
        return None


def _usage_of(response: Any) -> tuple[int, int]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return 0, 0
    return (
        int(getattr(usage, "prompt_tokens", 0) or 0),
        int(getattr(usage, "completion_tokens", 0) or 0),
    )


def wrap_openai(client: Any, *, provider: str | None = None, name: str = "gen_ai.client.inference") -> Any:
    """Patch ``client.chat.completions.create`` so every call becomes a span.

    Works with the official OpenAI SDK and anything that mirrors it (Groq,
    Mistral, Together, OpenRouter, DeepSeek, xAI, Cerebras, Fireworks, vLLM,
    LM Studio, llama.cpp). Instrumentation is fail-open: if the client shape is
    unfamiliar, the original client is returned untouched.
    """
    try:
        completions = client.chat.completions
        original = completions.create
    except AttributeError:
        return client

    resolved_provider = provider or _guess_provider(client)

    @functools.wraps(original)
    def create(*args: Any, **kwargs: Any) -> Any:
        model = str(kwargs.get("model") or "")
        with Span(
            name,
            "llm",
            provider=resolved_provider,
            model=model,
            operation="chat",
            input=kwargs.get("messages"),
        ) as span:
            response = original(*args, **kwargs)
            in_tok, out_tok = _usage_of(response)
            span.record_usage(
                input_tokens=in_tok,
                output_tokens=out_tok,
                output=_content_of(response),
            )
            return response

    try:
        completions.create = create
    except Exception:
        return client
    return client


def wrap_callable(fn, *, name: str | None = None, kind: str = "tool"):
    """Wrap a plain function as a span (tool calls, retrievals, DB queries)."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        with Span(name or getattr(fn, "__name__", "call"), kind):
            return fn(*args, **kwargs)

    return wrapper
