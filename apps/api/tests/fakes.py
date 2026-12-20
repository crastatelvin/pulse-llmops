"""Test doubles for model providers.

Production code contains **no** fake provider — a plausible-looking fabricated
completion is worse than an honest error. Tests still need to exercise the paths
that call a model, so they install a double here, in the test tree only.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections.abc import AsyncIterator
from typing import Any

from pulse_api.providers.base import LLMRequest, LLMResponse


class StubProvider:
    """Deterministic provider used only by the test suite."""

    name = "stub"
    kind = "test"

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[LLMRequest] = []

    def _text(self, request: LLMRequest) -> str:
        digest = hashlib.sha256(request.prompt.encode()).digest()
        rng = random.Random(int.from_bytes(digest[:8], "big"))
        # Judge prompts expect a JSON verdict; answer in that shape so the
        # scoring path (not just the parse-failure path) is exercised.
        if "rubric" in request.prompt.lower():
            score = round(rng.uniform(0.0, 1.0), 2)
            label = "pass" if score >= 0.5 else "fail"
            return json.dumps(
                {"score": score, "label": label, "explanation": "stub verdict for the test suite"}
            )
        words = ["recorded", "deterministic", "test", "response", "from", "stub", "provider"]
        return " ".join(rng.sample(words, k=4))

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.calls.append(request)
        if self.fail:
            raise RuntimeError("stub provider configured to fail")
        text = self._text(request)
        return LLMResponse(
            text=text,
            model=request.model or "stub-model",
            provider=self.name,
            input_tokens=max(1, len(request.prompt) // 4),
            output_tokens=max(1, len(text) // 4),
            latency_ms=1.0,
        )

    async def stream(self, request: LLMRequest) -> AsyncIterator[str]:
        self.calls.append(request)
        if self.fail:
            raise RuntimeError("stub provider configured to fail")
        for chunk in self._text(request).split(" "):
            yield chunk + " "


def install(monkeypatch: Any, provider: StubProvider | None = None) -> StubProvider:
    """Point every model call at the stub for the duration of a test."""
    stub = provider or StubProvider()

    async def fake_get_provider(_settings: Any, _requested: str | None = None) -> StubProvider:
        return stub

    async def fake_get_judge_provider(_settings: Any) -> StubProvider:
        return stub

    import pulse_api.evals.runner as runner
    import pulse_api.routes.datasets as datasets_route
    import pulse_api.routes.playground as playground_route
    import pulse_api.routes.prompts as prompts_route

    # Patch where the name is *used*: `from ..providers import get_provider`
    # binds it per module, so patching the package alone would not take effect.
    patched = []
    for module in (runner, datasets_route, playground_route, prompts_route):
        if hasattr(module, "get_provider"):
            monkeypatch.setattr(module, "get_provider", fake_get_provider)
            patched.append(f"{module.__name__}.get_provider")
        if hasattr(module, "get_judge_provider"):
            monkeypatch.setattr(module, "get_judge_provider", fake_get_judge_provider)
            patched.append(f"{module.__name__}.get_judge_provider")
    if not patched:  # pragma: no cover - guards against silent no-op patching
        raise AssertionError("the stub provider was not installed anywhere")
    return stub


def unit_vector(seed: int, dim: int = 768) -> list[float]:
    raw = [math.sin(seed + index * 0.37) for index in range(dim)]
    norm = math.sqrt(sum(value * value for value in raw)) or 1.0
    return [value / norm for value in raw]
