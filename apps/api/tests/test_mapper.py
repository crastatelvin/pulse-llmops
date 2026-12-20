"""Unit tests: OTLP mapping across naming generations."""

from __future__ import annotations

from datetime import UTC, datetime

from pulse_api.otlp.mapper import RawSpan, map_span, to_uuid


def raw(**overrides) -> RawSpan:
    now = int(datetime.now(tz=UTC).timestamp() * 1e9)
    base = dict(
        trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
        span_id="00f067aa0ba902b7",
        parent_span_id=None,
        name="chat",
        start_ns=now,
        end_ns=now + 500_000_000,
        attributes={},
        resource={"service.name": "test"},
        status="ok",
    )
    base.update(overrides)
    return RawSpan(**base)


def test_uuid_normalisation_is_stable():
    first = to_uuid("4bf92f3577b34da6a3ce929d0e0e4736")
    second = to_uuid("4bf92f3577b34da6a3ce929d0e0e4736")
    assert first == second
    assert first == "4bf92f35-77b3-4da6-a3ce-929d0e0e4736"
    # Non-hex ids still map to a stable uuid (never a crash).
    assert to_uuid("not-a-trace") == to_uuid("not-a-trace")


def test_maps_current_semconv_names():
    span = raw(
        attributes={
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "groq",
            "gen_ai.request.model": "llama-3.1-8b-instant",
            "gen_ai.usage.input_tokens": 412,
            "gen_ai.usage.output_tokens": 128,
            "session.id": "s-1",
            "user.id": "u-1",
            "gen_ai.input.messages": "hello",
            "gen_ai.output.messages": "hi",
        }
    )
    record = map_span(span, project_id="p")
    assert record is not None
    assert record.kind == "llm"
    assert record.model == "llama-3.1-8b-instant"
    assert record.provider == "groq"
    assert record.input_tokens == 412
    assert record.output_tokens == 128
    assert record.latency_ms == 500
    assert record.session_id == "s-1"
    assert record.cost_usd > 0
    assert record.payload == {"input": "hello", "output": "hi"}


def test_maps_legacy_pre_1_42_names():
    span = raw(
        attributes={
            "gen_ai.system": "openai",
            "gen_ai.request.model": "gpt-4o-mini",
            "gen_ai.usage.prompt_tokens": 1000,
            "gen_ai.usage.completion_tokens": 500,
        }
    )
    record = map_span(span, project_id="p")
    assert record is not None
    assert record.provider == "openai"
    assert record.input_tokens == 1000
    assert record.output_tokens == 500
    # 1000 * 0.15/1M + 500 * 0.60/1M
    assert round(record.cost_usd, 8) == 0.00045


def test_maps_openinference_names():
    span = raw(
        attributes={
            "llm.model_name": "gpt-4o",
            "llm.provider": "openai",
            "llm.token_count.prompt": 10,
            "llm.token_count.completion": 20,
            "input.value": "question",
            "output.value": "answer",
        }
    )
    record = map_span(span, project_id="p")
    assert record is not None
    assert record.model == "gpt-4o"
    assert record.input_tokens == 10
    assert record.output_tokens == 20


def test_kind_inference_for_tools_and_agents():
    tool = raw(attributes={"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "crm"})
    agent = raw(attributes={"gen_ai.operation.name": "invoke_agent"})
    unknown = raw(name="something.custom")
    assert map_span(tool, project_id="p").kind == "tool"
    assert map_span(agent, project_id="p").kind == "agent"
    assert map_span(unknown, project_id="p").kind == "other"


def test_error_status_wins_over_span_status():
    span = raw(status="ok", attributes={"error.type": "TimeoutError", "error.message": "too slow"})
    record = map_span(span, project_id="p")
    assert record.status == "error"
    assert record.error_type == "TimeoutError"


def test_capture_mode_metadata_drops_payloads():
    span = raw(attributes={"gen_ai.usage.input_tokens": 5, "gen_ai.input.messages": "secret text"})
    record = map_span(span, project_id="p", capture_mode="metadata")
    assert record.payload == {"_capture": "metadata"}
    assert record.input_tokens == 5


def test_pii_redaction_applied_to_payloads():
    span = raw(attributes={"gen_ai.input.messages": "write to alice@example.com or call +1 555 010 9999"})
    record = map_span(span, project_id="p", pii_policy="redact")
    text = str(record.payload)
    assert "alice@example.com" not in text
    assert "redacted" in text


def test_unknown_model_records_zero_cost_but_flags_it():
    span = raw(attributes={"gen_ai.request.model": "totally-unknown-model-9000"})
    record = map_span(span, project_id="p")
    assert record.cost_usd == 0.0
    assert record.attributes.get("pulse.cost.estimated") == "unknown_price"
