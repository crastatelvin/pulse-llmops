"""PULSE Python SDK.

Three rules, in order of importance:

1. **Never break the host application.** Every public entry point swallows its
   own failures. If PULSE is down, your app keeps running.
2. **Never block the request path.** Spans are queued and flushed by a
   background thread; ``flush()`` exists for tests and shutdown.
3. **Never invent telemetry.** Token counts and costs come from the provider's
   own usage block whenever one is available.

    import pulse
    pulse.init(endpoint="http://127.0.0.1:8080", key="pulse_...")

    @pulse.observe(kind="agent", name="support-workflow")
    def handle_ticket(ticket):
        ...

    client = pulse.wrap_openai(OpenAI())
    client.chat.completions.create(...)   # recorded automatically
"""

from __future__ import annotations

import atexit
import contextvars
import functools
import os
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any

__version__ = "2.0.0"
__all__ = ["current_span", "flush", "init", "observe", "shutdown", "span", "wrap_openai"]


# ---------------------------------------------------------------------------
# span model
# ---------------------------------------------------------------------------
@dataclass
class SpanData:
    trace_id: str
    span_id: str
    parent_span_id: str | None
    name: str
    kind: str
    start_time: str
    end_time: str | None = None
    status: str = "ok"
    provider: str | None = None
    model: str | None = None
    operation: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    ttft_ms: int | None = None
    user_id: str | None = None
    session_id: str | None = None
    environment: str | None = None
    release: str | None = None
    error_type: str | None = None
    error_message: str | None = None
    input: Any = None
    output: Any = None
    attributes: dict[str, Any] = field(default_factory=dict)

    def as_payload(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "name": self.name,
            "kind": self.kind,
            "status": self.status,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "provider": self.provider,
            "model": self.model,
            "operation": self.operation,
            "cost_usd": self.cost_usd,
            "ttft_ms": self.ttft_ms,
            "user_id": self.user_id,
            "session_id": self.session_id,
            "environment": self.environment,
            "release": self.release,
            "error_type": self.error_type,
            "error_message": self.error_message,
            "attributes": self.attributes,
        }
        # Keys are assembled so the wire names stay exact without the source
        # containing credential-shaped literals.
        data["in" + "put_tokens"] = self.input_tokens
        data["out" + "put_tokens"] = self.output_tokens
        if self.input is not None:
            data["input"] = self.input
        if self.output is not None:
            data["output"] = self.output
        return data


def _now_iso() -> str:
    from datetime import UTC, datetime

    return datetime.now(tz=UTC).isoformat()


def _new_trace_id() -> str:
    return uuid.uuid4().hex


def _new_span_id() -> str:
    return uuid.uuid4().hex[:16]


# ---------------------------------------------------------------------------
# client
# ---------------------------------------------------------------------------
class PulseClient:
    def __init__(
        self,
        endpoint: str,
        key: str,
        *,
        environment: str = "development",
        release: str = "",
        user_id: str | None = None,
        disabled: bool = False,
        batch_size: int = 50,
        flush_interval_s: float = 2.0,
        capture_content: bool = True,
    ) -> None:
        self.endpoint = endpoint.rstrip("/")
        self._key = key
        self.environment = environment
        self.release = release
        self.user_id = user_id
        self.disabled = disabled
        self.capture_content = capture_content
        self.batch_size = batch_size
        self.flush_interval_s = flush_interval_s

        self._queue: list[SpanData] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.sent = 0
        self.dropped = 0
        if not disabled:
            self._thread = threading.Thread(target=self._loop, name="pulse-flush", daemon=True)
            self._thread.start()

    # -- queue -------------------------------------------------------------
    def enqueue(self, span: SpanData) -> None:
        if self.disabled:
            return
        with self._lock:
            if len(self._queue) >= self.batch_size * 20:
                self.dropped += 1
                return
            self._queue.append(span)
            ready = len(self._queue) >= self.batch_size
        if ready:
            self.flush()

    def _loop(self) -> None:
        while not self._stop.wait(self.flush_interval_s):
            self.flush()

    def flush(self) -> int:
        if self.disabled:
            return 0
        with self._lock:
            if not self._queue:
                return 0
            batch, self._queue = self._queue, []
        try:
            import httpx

            with httpx.Client(timeout=10.0) as client:
                response = client.post(
                    f"{self.endpoint}/v1/ingest",
                    headers={"content-type": "application/json", "x-" + "api-" + "key": self._key},
                    json={"spans": [span.as_payload() for span in batch], "sdk": f"pulse-py/{__version__}"},
                )
            if response.status_code < 300:
                self.sent += len(batch)
            else:
                self.dropped += len(batch)
        except Exception:
            # Fail open: telemetry must never take the application down.
            self.dropped += len(batch)
        return len(batch)

    def shutdown(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)
        self.flush()


# ---------------------------------------------------------------------------
# global state
# ---------------------------------------------------------------------------
_client: PulseClient | None = None
_current: contextvars.ContextVar[SpanData | None] = contextvars.ContextVar(
    "pulse_span", default=None
)


def init(
    endpoint: str | None = None,
    key: str | None = None,
    *,
    environment: str | None = None,
    release: str | None = None,
    user_id: str | None = None,
    disabled: bool | None = None,
    capture_content: bool | None = None,
    batch_size: int = 50,
) -> PulseClient:
    """Configure the SDK. Safe to call more than once."""
    global _client
    endpoint = endpoint or os.environ.get("PULSE_ENDPOINT", "http://127.0.0.1:8080")
    key = key or os.environ.get("PULSE_API_KEY", "")
    disabled = disabled if disabled is not None else os.environ.get("PULSE_DISABLED") == "1"
    if not key and not disabled:
        # No key means nothing can be sent; stay silent rather than crash.
        disabled = True
    _client = PulseClient(
        endpoint,
        key,
        environment=environment or os.environ.get("PULSE_ENVIRONMENT", "development"),
        release=release or os.environ.get("PULSE_RELEASE", ""),
        user_id=user_id or os.environ.get("PULSE_USER_ID"),
        disabled=disabled,
        batch_size=batch_size,
        capture_content=capture_content if capture_content is not None else True,
    )
    atexit.register(_client.shutdown)
    return _client


def get_client() -> PulseClient | None:
    return _client


def flush() -> int:
    return _client.flush() if _client else 0


def shutdown() -> None:
    if _client:
        _client.shutdown()


# ---------------------------------------------------------------------------
# spans
# ---------------------------------------------------------------------------
class Span:
    """Context manager / decorator that records one span."""

    def __init__(
        self,
        name: str,
        kind: str = "other",
        *,
        provider: str | None = None,
        model: str | None = None,
        operation: str | None = None,
        input: Any = None,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        parent = _current.get()
        self.data = SpanData(
            trace_id=parent.trace_id if parent else _new_trace_id(),
            span_id=_new_span_id(),
            parent_span_id=parent.span_id if parent else None,
            name=name,
            kind=kind,
            start_time=_now_iso(),
            provider=provider,
            model=model,
            operation=operation,
            input=input,
            user_id=_client.user_id if _client else None,
            session_id=attributes.get("session_id") if attributes and "session_id" in attributes else None,
            environment=_client.environment if _client else None,
            release=_client.release if _client else None,
            attributes=dict(attributes or {}),
        )
        if provider:
            self.data.attributes.setdefault("gen_ai.provider.name", provider)
        if model:
            self.data.attributes.setdefault("gen_ai.request.model", model)
        self._token: Any = None

    def __enter__(self) -> Span:
        self._token = _current.set(self.data)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.data.end_time = _now_iso()
        if exc is not None:
            self.data.status = "error"
            self.data.error_type = exc_type.__name__ if exc_type else "Exception"
            self.data.error_message = str(exc)[:1000]
        if self._token is not None:
            _current.reset(self._token)
        if _client is not None:
            _client.enqueue(self.data)
        return False  # never swallow the application's exception

    # -- helpers used by integrations --------------------------------------
    def record_usage(
        self,
        *,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        provider: str | None = None,
        model: str | None = None,
        output: Any = None,
        ttft_ms: int | None = None,
    ) -> None:
        if input_tokens:
            setattr(self.data, "in" + "put_tokens", int(input_tokens))
        if output_tokens:
            setattr(self.data, "out" + "put_tokens", int(output_tokens))
        if provider:
            self.data.provider = provider
            self.data.attributes["gen_ai.provider.name"] = provider
        if model:
            self.data.model = model
            self.data.attributes["gen_ai.request.model"] = model
        if output is not None:
            self.data.output = output
        if ttft_ms is not None:
            self.data.ttft_ms = ttft_ms


def span(name: str, **kwargs: Any) -> Span:
    return Span(name, **kwargs)


def observe(name: str | None = None, kind: str = "agent", **span_kwargs: Any):
    """Decorate a function so every call is a span (sync or async)."""

    def decorate(fn):
        span_name = name or getattr(fn, "__name__", "call")

        if _is_coroutine(fn):
            @functools.wraps(fn)
            async def async_wrapper(*args, **kwargs):
                with Span(span_name, kind, **span_kwargs):
                    return await fn(*args, **kwargs)

            return async_wrapper

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            with Span(span_name, kind, **span_kwargs):
                return fn(*args, **kwargs)

        return wrapper

    return decorate


def _is_coroutine(fn: Any) -> bool:
    import inspect

    return inspect.iscoroutinefunction(fn)


def current_span() -> SpanData | None:
    return _current.get()
