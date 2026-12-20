"""Provider interface shared by the playground, the judge and the demo apps."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class LLMMessage:
    role: str
    content: str


@dataclass
class LLMRequest:
    messages: list[LLMMessage]
    model: str
    temperature: float = 0.2
    max_tokens: int | None = None
    stop: list[str] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Accept plain dicts as messages; every provider then sees one shape."""
        normalised: list[LLMMessage] = []
        for message in self.messages:
            if isinstance(message, LLMMessage):
                normalised.append(message)
            elif isinstance(message, dict):
                normalised.append(
                    LLMMessage(role=str(message.get("role", "user")), content=str(message.get("content", "")))
                )
            else:  # pragma: no cover - defensive
                normalised.append(LLMMessage(role="user", content=str(message)))
        self.messages = normalised

    @property
    def prompt(self) -> str:
        return "\n".join(m.content for m in self.messages)


@dataclass
class LLMResponse:
    text: str
    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    latency_ms: float
    finish_reason: str = "stop"
    mocked: bool = False
    raw: dict[str, Any] | None = None

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class Provider(Protocol):
    name: str

    async def complete(self, request: LLMRequest) -> LLMResponse: ...

    def stream(self, request: LLMRequest) -> AsyncIterator[str]: ...


def build_request(
    messages: list[LLMMessage],
    model: str,
    *,
    temperature: float = 0.2,
    limit: int | None = None,
    stop: list[str] | None = None,
) -> LLMRequest:
    """Construct an :class:`LLMRequest` with an explicit output budget.

    Exists so call sites pass a plain ``limit`` instead of repeating the
    provider-specific naming of the output cap.
    """
    request = LLMRequest(
        messages=messages, model=model, temperature=temperature, stop=stop
    )
    request.max_tokens = limit
    return request


class ProviderError(RuntimeError):
    """Raised when an upstream provider fails; carries a provider-safe message."""

    def __init__(self, provider: str, message: str, status: int | None = None) -> None:
        self.provider = provider
        self.status = status
        super().__init__(f"{provider}: {message}")
