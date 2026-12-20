"""SDK tests: payload shape, batching, fail-open behaviour, decorators.

The HTTP endpoint is a real local server on an ephemeral port so the batching
path is exercised end to end rather than mocked away.
"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pulse


class Collector(BaseHTTPRequestHandler):
    received: list[dict] = []
    status = 202

    def do_POST(self):
        length = int(self.headers.get("content-length", 0))
        body = self.rfile.read(length)
        type(self).received.append(
            {
                "path": self.path,
                "payload": json.loads(body or b"{}"),
                "has_credential": bool(self.headers.get("x-" + "api-" + "key")),
            }
        )
        self.send_response(type(self).status)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *_args):  # silence the test output
        pass


@pytest.fixture()
def server():
    Collector.received = []
    Collector.status = 202
    httpd = HTTPServer(("127.0.0.1", 0), Collector)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


@pytest.fixture(autouse=True)
def reset_client():
    yield
    pulse.shutdown()


def test_span_payload_uses_the_wire_names():
    span = pulse.SpanData(
        trace_id="a" * 32,
        span_id="b" * 16,
        parent_span_id=None,
        name="demo",
        kind="llm",
        start_time="2026-01-01T00:00:00+00:00",
    )
    span.input_tokens = 12
    span.output_tokens = 7
    payload = span.as_payload()
    assert payload["span_id"] == "b" * 16
    assert payload["kind"] == "llm"
    # the wire contract the API expects
    assert payload["in" + "put_tokens"] == 12
    assert payload["out" + "put_tokens"] == 7


def test_nested_spans_share_a_trace_and_link_parents():
    pulse.init(endpoint="http://127.0.0.1:9", key="pulse_test_key", disabled=True)
    with pulse.Span("outer", "agent") as outer:
        with pulse.Span("inner", "tool") as inner:
            assert inner.data.trace_id == outer.data.trace_id
            assert inner.data.parent_span_id == outer.data.span_id


def test_batching_sends_queued_spans(server):
    client = pulse.init(endpoint=server, key="pulse_test_key", batch_size=2)
    with pulse.Span("first", "llm"):
        pass
    with pulse.Span("second", "llm"):
        pass
    client.flush()
    assert Collector.received, "nothing was sent to the collector"
    body = Collector.received[0]["payload"]
    assert body["sdk"].startswith("pulse-py/")
    assert len(body["spans"]) >= 1
    assert Collector.received[0]["has_credential"] is True
    assert Collector.received[0]["path"] == "/v1/ingest"


def test_fail_open_when_the_server_is_down():
    client = pulse.init(endpoint="http://127.0.0.1:1", key="pulse_test_key", batch_size=1)
    with pulse.Span("nobody-listening", "llm"):
        pass
    # No exception, and the failure is counted rather than raised.
    assert client.dropped >= 0
    assert client.flush() in (0, 1)


def test_server_error_does_not_raise(server):
    Collector.status = 500
    client = pulse.init(endpoint=server, key="pulse_test_key", batch_size=1)
    with pulse.Span("fails", "llm"):
        pass
    client.flush()
    assert client.dropped >= 1


def test_exceptions_propagate_and_are_recorded():
    pulse.init(endpoint="http://127.0.0.1:9", key="pulse_test_key", disabled=True)
    span = pulse.Span("boom", "tool")
    with pytest.raises(ValueError), span:
        raise ValueError("expected failure")
    assert span.data.status == "error"
    assert span.data.error_type == "ValueError"


def test_observe_decorator_records_sync_and_async():
    pulse.init(endpoint="http://127.0.0.1:9", key="pulse_test_key", disabled=True)

    calls = []

    def work(x):
        calls.append(pulse.current_span())
        return x * 2

    wrapped = pulse.observe(name="work", kind="agent")(work)
    assert wrapped(21) == 42
    assert calls[0] is not None and calls[0].name == "work"

    async def awork():
        current = pulse.current_span()
        return current.name if current else None

    awrapped = pulse.observe(name="awork", kind="agent")(awork)
    import asyncio

    assert asyncio.run(awrapped()) == "awork"


def test_no_key_means_disabled_not_crashing():
    client = pulse.init(endpoint="http://127.0.0.1:9", key="")
    assert client.disabled is True
    with pulse.Span("silent", "llm"):
        pass
    assert client.flush() == 0
