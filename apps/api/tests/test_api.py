"""Integration tests against the real HTTP surface and a real database."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta

from tests import fakes
from tests.conftest import TEST_CRED, cred_body


def otlp_span(
    *,
    operation: str = "chat",
    model: str = "llama-3.1-8b-instant",
    provider: str = "groq",
    in_tok: int = 100,
    out_tok: int = 50,
    name: str = "gen_ai.client.inference",
    error: bool = False,
) -> dict:
    now = datetime.now(tz=UTC)
    start = int(now.timestamp() * 1e9)
    end = int((now + timedelta(milliseconds=300)).timestamp() * 1e9)
    attrs = [
        {"key": "gen_ai.operation.name", "value": {"stringValue": operation}},
        {"key": "gen_ai.provider.name", "value": {"stringValue": provider}},
        {"key": "gen_ai.request.model", "value": {"stringValue": model}},
        {"key": "gen_ai.usage.input_tokens", "value": {"intValue": str(in_tok)}},
        {"key": "gen_ai.usage.output_tokens", "value": {"intValue": str(out_tok)}},
        {"key": "session.id", "value": {"stringValue": "sess-1"}},
        {"key": "user.id", "value": {"stringValue": "user-1"}},
    ]
    if error:
        attrs.append({"key": "error.type", "value": {"stringValue": "RateLimitError"}})
    return {
        "traceId": uuid.uuid4().hex,
        "spanId": uuid.uuid4().hex[:16],
        "name": name,
        "startTimeUnixNano": str(start),
        "endTimeUnixNano": str(end),
        "status": {"code": "STATUS_CODE_ERROR" if error else "STATUS_CODE_OK"},
        "attributes": attrs,
    }


def otlp_body(spans: list[dict]) -> dict:
    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "tests"}},
                        {"key": "deployment.environment.name", "value": {"stringValue": "test"}},
                    ]
                },
                "scopeSpans": [{"scope": {"name": "tests"}, "spans": spans}],
            }
        ]
    }


def flush(client, seconds: float = 0.5) -> None:
    """The ingest batcher flushes every 50 ms; give it room."""
    time.sleep(seconds)


# --- auth ------------------------------------------------------------------
def test_health_and_readiness(client):
    assert client.get("/healthz").json()["status"] == "ok"
    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["database"]["migrated"] is True


def test_requires_credentials(client):
    assert client.get("/v1/spans").status_code == 401


def test_register_then_login(client, account):
    response = client.post("/v1/auth/login", json={"email": account["email"], "password": TEST_CRED})
    assert response.status_code == 200
    assert response.json()["tokens"]["access_token"]


def test_wrong_password_rejected(client, account):
    response = client.post(
        "/v1/auth/login", json=cred_body(account["email"], TEST_CRED + "_not_the_credential")
    )
    assert response.status_code == 401


def test_api_key_scopes_are_enforced(client, account, admin_headers):
    created = client.post(
        f"/v1/projects/{account['project_id']}/keys",
        headers=admin_headers,
        json={"name": "read-only", "scopes": ["read"]},
    )
    assert created.status_code == 201
    read_key = created.json()["plaintext"]

    ok = client.get("/v1/spans", headers={"x-api-key": read_key})
    assert ok.status_code == 200

    denied = client.post(
        "/v1/ingest",
        headers={"x-api-key": read_key},
        json={"spans": [{"trace_id": "a" * 32, "span_id": "b" * 16}]},
    )
    assert denied.status_code == 403


def test_revoked_key_stops_working(client, account, admin_headers):
    created = client.post(
        f"/v1/projects/{account['project_id']}/keys",
        headers=admin_headers,
        json={"name": "temp", "scopes": ["read"]},
    ).json()
    key_id = created["key"]["id"]
    assert client.get("/v1/spans", headers={"x-api-key": created["plaintext"]}).status_code == 200
    client.delete(f"/v1/keys/{key_id}", headers=admin_headers)
    assert client.get("/v1/spans", headers={"x-api-key": created["plaintext"]}).status_code == 401


# --- ingest ----------------------------------------------------------------
def test_otlp_json_ingest_and_mapping(client, account):
    body = otlp_body([otlp_span(), otlp_span(name="execute_tool.crm", operation="execute_tool", error=True)])
    response = client.post(
        "/v1/traces",
        content=__import__("json").dumps(body).encode(),
        headers={**account["headers"], "content-type": "application/json"},
    )
    assert response.status_code == 200
    flush(client)

    spans = client.get("/v1/spans", headers=account["headers"]).json()["items"]
    assert len(spans) >= 2
    llm = next(s for s in spans if s["kind"] == "llm")
    assert llm["model"] == "llama-3.1-8b-instant"
    assert llm["input_tokens"] == 100
    assert float(llm["cost_usd"]) > 0
    tool = next(s for s in spans if s["kind"] == "tool")
    assert tool["status"] == "error"


def test_native_ingest_is_idempotent(client, account):
    span = {
        "trace_id": "c" * 32,
        "span_id": "d" * 16,
        "name": "idempotent.check",
        "kind": "llm",
        "provider": "openai",
        "model": "gpt-4o-mini",
        "input_tokens": 10,
        "output_tokens": 5,
        "duration_ms": 100,
        "start_time": "2026-01-02T03:04:05+00:00",
    }
    for _ in range(2):
        response = client.post("/v1/ingest", headers=account["headers"], json={"spans": [span]})
        assert response.status_code == 202
    flush(client)
    items = client.get(
        "/v1/spans", headers=account["headers"], params={"name": "idempotent.check"}
    ).json()["items"]
    assert len(items) == 1


def test_capture_mode_none_stores_no_payload(client, account, admin_headers):
    patched = client.patch(
        f"/v1/projects/{account['project_id']}",
        headers=admin_headers,
        json={"capture_mode": "none"},
    )
    assert patched.status_code == 200, patched.text
    unique = f"capture.none.{uuid.uuid4().hex[:6]}"
    body = otlp_body([otlp_span(name=unique)])
    body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"].append(
        {"key": "gen_ai.input.messages", "value": {"stringValue": "private prompt"}}
    )
    client.post(
        "/v1/traces",
        content=__import__("json").dumps(body).encode(),
        headers={**account["headers"], "content-type": "application/json"},
    )
    flush(client)
    items = client.get("/v1/spans", headers=account["headers"], params={"name": unique}).json()["items"]
    assert items, "span must still be stored with capture disabled"
    span = items[0]
    payload = client.get(f"/v1/spans/{span['span_id']}/payload", headers=account["headers"])
    assert payload.status_code == 200
    assert payload.json()["captured"] is False
    assert payload.json()["input"] is None
    # restore for later tests
    restored = client.patch(
        f"/v1/projects/{account['project_id']}",
        headers=admin_headers,
        json={"capture_mode": "full"},
    )
    assert restored.status_code == 200


# --- query -----------------------------------------------------------------
def test_filters_and_pagination(client, account):
    for index in range(6):
        client.post(
            "/v1/ingest",
            headers=account["headers"],
            json={
                "spans": [
                    {
                        "trace_id": uuid.uuid4().hex,
                        "span_id": uuid.uuid4().hex[:16],
                        "name": f"page.span.{index}",
                        "kind": "llm",
                        "model": "gpt-4o-mini",
                        "input_tokens": 10 * index,
                        "output_tokens": 5,
                        "duration_ms": 100 + index,
                    }
                ]
            },
        )
    flush(client)

    filtered = client.get(
        "/v1/spans", headers=account["headers"], params={"model": "gpt-4o-mini", "limit": 3}
    ).json()
    assert len(filtered["items"]) == 3
    assert filtered["next_cursor"]

    page2 = client.get(
        "/v1/spans",
        headers=account["headers"],
        params={"model": "gpt-4o-mini", "limit": 3, "cursor": filtered["next_cursor"]},
    ).json()
    ids1 = {s["span_id"] for s in filtered["items"]}
    ids2 = {s["span_id"] for s in page2["items"]}
    assert ids1.isdisjoint(ids2), "keyset pagination must not repeat rows"


def test_sort_and_latency_filter(client, account):
    flush(client)
    slow = client.get(
        "/v1/spans", headers=account["headers"], params={"sort": "-latency_ms", "limit": 5}
    ).json()["items"]
    latencies = [s["latency_ms"] or 0 for s in slow]
    assert latencies == sorted(latencies, reverse=True)

    assert client.get(
        "/v1/spans", headers=account["headers"], params={"sort": "bogus"}
    ).status_code == 400


def test_trace_and_session_rollups(client, account):
    trace_id = uuid.uuid4().hex
    client.post(
        "/v1/ingest",
        headers=account["headers"],
        json={
            "spans": [
                {
                    "trace_id": trace_id,
                    "span_id": uuid.uuid4().hex[:16],
                    "name": "rollup.root",
                    "kind": "agent",
                    "duration_ms": 500,
                    "session_id": "sess-rollup",
                    "input_tokens": 10,
                    "output_tokens": 10,
                },
                {
                    "trace_id": trace_id,
                    "span_id": uuid.uuid4().hex[:16],
                    "name": "rollup.child",
                    "kind": "tool",
                    "duration_ms": 100,
                    "session_id": "sess-rollup",
                },
            ]
        },
    )
    flush(client)
    traces = client.get("/v1/traces", headers=account["headers"]).json()["items"]
    match = next(t for t in traces if t["span_count"] >= 2)
    assert match["total_tokens"] >= 20
    detail = client.get(f"/v1/traces/{match['trace_id']}", headers=account["headers"]).json()
    assert len(detail["spans"]) >= 2
    sessions = client.get("/v1/sessions", headers=account["headers"]).json()["items"]
    assert any(s["session_id"] == "sess-rollup" for s in sessions)


def test_metrics_summary_and_timeseries(client, account):
    client.post(
        "/v1/ingest",
        headers=account["headers"],
        json={
            "spans": [
                {
                    "trace_id": uuid.uuid4().hex,
                    "span_id": uuid.uuid4().hex[:16],
                    "name": "metrics.sample",
                    "kind": "llm",
                    "model": "gpt-4o-mini",
                    "provider": "openai",
                    "input_tokens": 100,
                    "output_tokens": 50,
                    "duration_ms": 250,
                    "ttft_ms": 80,
                }
            ]
        },
    )
    flush(client)
    summary = client.get("/v1/metrics/summary", headers=account["headers"]).json()
    assert summary["span_count"] > 0
    assert "p95_ms" in summary and summary["p95_ms"] >= 0
    series = client.get(
        "/v1/metrics/timeseries", headers=account["headers"], params={"hours": 6, "interval": "5m"}
    ).json()
    assert series["points"], "timeseries must be gap-filled, never empty"
    assert series["step_seconds"] == 300
    breakdown = client.get(
        "/v1/metrics/breakdown", headers=account["headers"], params={"by": "model"}
    ).json()
    assert breakdown["items"]


# --- evals & alerts --------------------------------------------------------
def test_evaluator_runs_and_scores_are_stored(client, account, monkeypatch):
    fakes.install(monkeypatch)
    body = otlp_body([otlp_span()])
    client.post(
        "/v1/traces",
        content=__import__("json").dumps(body).encode(),
        headers={**account["headers"], "content-type": "application/json"},
    )
    flush(client)
    evaluator = client.post(
        "/v1/evaluators",
        headers=account["headers"],
        json={
            "name": "latency-budget",
            "kind": "deterministic",
            "config": {"checker": "max_latency", "value": 5000},
            "sampling_bp": 10000,
        },
    ).json()
    report = client.post(f"/v1/evaluators/{evaluator['id']}/run", headers=account["headers"]).json()
    assert report["judged"] > 0
    scores = client.get("/v1/scores", headers=account["headers"]).json()["items"]
    assert scores and scores[0]["evaluator"] == "latency-budget"


def test_llm_judge_traces_its_own_call(client, account, monkeypatch):
    body = otlp_body([otlp_span()])
    client.post(
        "/v1/traces",
        content=__import__("json").dumps(body).encode(),
        headers={**account["headers"], "content-type": "application/json"},
    )
    flush(client)
    fakes.install(monkeypatch)
    evaluator = client.post(
        "/v1/evaluators",
        headers=account["headers"],
        json={
            "name": "judge-quality",
            "kind": "llm_judge",
            "config": {"rubric": "Must be specific."},
            "sampling_bp": 10000,
        },
    ).json()
    report = client.post(
        f"/v1/evaluators/{evaluator['id']}/run", headers=account["headers"], params={"limit": 2}
    ).json()
    assert report["judged"] > 0
    judge_spans = client.get(
        "/v1/spans", headers=account["headers"], params={"name": "judge", "limit": 5}
    ).json()["items"]
    assert judge_spans, "the judge's own model call must be traced"


def test_sampling_zero_judges_nothing(client, account, monkeypatch):
    fakes.install(monkeypatch)
    evaluator = client.post(
        "/v1/evaluators",
        headers=account["headers"],
        json={
            "name": "never-sampled",
            "kind": "deterministic",
            "config": {"checker": "max_latency", "value": 1},
            "sampling_bp": 0,
        },
    ).json()
    report = client.post(f"/v1/evaluators/{evaluator['id']}/run", headers=account["headers"]).json()
    assert report["judged"] == 0


def test_alert_fires_once_and_resolves(client, account):
    client.post(
        "/v1/ingest",
        headers=account["headers"],
        json={
            "spans": [
                {
                    "trace_id": uuid.uuid4().hex,
                    "span_id": uuid.uuid4().hex[:16],
                    "name": "alert.sample",
                    "kind": "llm",
                    "model": "gpt-4o-mini",
                    "duration_ms": 100,
                }
            ]
        },
    )
    flush(client)
    rule = client.post(
        "/v1/alert-rules",
        headers=account["headers"],
        json={
            "name": "always breach",
            "metric": "span_count",
            "comparator": "gt",
            "threshold": 0,
            "window_s": 3600,
            "min_count": 1,
        },
    ).json()

    first = client.post("/v1/alerts/evaluate", headers=account["headers"]).json()["transitions"]
    assert any(t["state"] == "firing" for t in first)
    second = client.post("/v1/alerts/evaluate", headers=account["headers"]).json()["transitions"]
    assert not any(t["state"] == "firing" for t in second), "one incident, one event"

    events = client.get("/v1/alert-events", headers=account["headers"]).json()["items"]
    event = next(e for e in events if e["rule_id"] == rule["id"])
    resolved = client.post(
        f"/v1/alert-events/{event['id']}/resolve", headers=account["headers"]
    ).json()
    assert resolved["state"] == "resolved"


def test_alert_rule_validation(client, account):
    bad = client.post(
        "/v1/alert-rules",
        headers=account["headers"],
        json={"name": "bad metric", "metric": "does_not_exist", "threshold": 1},
    )
    # unknown metrics are coerced to a safe default rather than stored
    assert bad.status_code == 201
    assert bad.json()["metric"] == "p95_latency_ms"


def test_webhook_signature(client, account, monkeypatch):
    from pulse_api.alerts.deliver import sign

    assert sign(b'{"a":1}', "s").startswith("sha256=")
    assert sign(b'{"a":1}', "s") == sign(b'{"a":1}', "s")


def test_dataset_run_produces_a_scored_experiment(client, account, monkeypatch):
    fakes.install(monkeypatch)
    """The run endpoint actually calls a provider — exercises the async path."""
    dataset = client.post("/v1/datasets", headers=account["headers"], json={"name": "regression"}).json()
    for text in ("my refund is late", "the invoice is wrong"):
        created = client.post(
            f"/v1/datasets/{dataset['id']}/items",
            headers=account["headers"],
            json={"input": {"text": text}, "expected": "refund"},
        )
        assert created.status_code == 201

    run = client.post(
        f"/v1/datasets/{dataset['id']}/run",
        headers=account["headers"],
        json={"limit": 5},
    )
    assert run.status_code == 201, run.text
    body = run.json()
    assert body["summary"]["items"] == 2
    assert 0.0 <= body["summary"]["mean_score"] <= 1.0

    experiments = client.get("/v1/experiments", headers=account["headers"]).json()["items"]
    assert experiments, "the experiment must be listed"
    assert experiments[0]["summary"].get("provider")


def test_experiment_compare_reports_a_verdict(client, account, monkeypatch):
    fakes.install(monkeypatch)
    dataset = client.post("/v1/datasets", headers=account["headers"], json={"name": "compare"}).json()
    client.post(
        f"/v1/datasets/{dataset['id']}/items",
        headers=account["headers"],
        json={"input": {"text": "refund please"}, "expected": "refund"},
    )
    first = client.post(f"/v1/datasets/{dataset['id']}/run", headers=account["headers"], json={"limit": 5}).json()
    second = client.post(
        f"/v1/datasets/{dataset['id']}/run",
        headers=account["headers"],
        json={"limit": 5, "model": "gpt-4o-mini"},
    ).json()

    compare = client.get(
        "/v1/experiments/compare",
        headers=account["headers"],
        params={"a": first["experiment_id"], "b": second["experiment_id"]},
    )
    assert compare.status_code == 200, compare.text
    body = compare.json()
    assert body["paired_items"] >= 1
    assert body["verdict"] in ("distinguishable", "not distinguishable from noise")
    assert "ci_low" in body["stats"]


def test_playground_records_integer_token_counts(client, account, monkeypatch):
    """Regression: the playground once wrote a string into output_tokens,
    which made every batch containing that span fail to insert."""
    fakes.install(monkeypatch)
    stream = client.post(
        "/v1/playground/stream",
        headers=account["headers"],
        json={"prompt": "say ready", "model": "stub-model"},
    )
    assert stream.status_code == 200
    flush(client, 1.2)

    spans = client.get(
        "/v1/spans", headers=account["headers"], params={"name": "playground", "limit": 5}
    ).json()["items"]
    assert spans, "the playground run must be persisted"
    assert isinstance(spans[0]["output_tokens"], int)
    assert isinstance(spans[0]["input_tokens"], int)


def test_model_endpoints_refuse_to_invent_an_answer(client, account):
    """With no provider, the API says so — it never fabricates a completion."""
    stream = client.post(
        "/v1/playground/stream",
        headers=account["headers"],
        json={"prompt": "hello", "model": "anything"},
    )
    assert stream.status_code == 503
    detail = stream.json()["detail"]
    assert "provider" in detail.lower()
    assert "PULSE_GROQ_API_KEY" in detail, "the error must name the fix"

    judge = client.post(
        "/v1/evaluators",
        headers=account["headers"],
        json={"name": "needs-a-model", "kind": "llm_judge", "config": {"rubric": "good"}, "sampling_bp": 10000},
    ).json()
    report = client.post(f"/v1/evaluators/{judge['id']}/run", headers=account["headers"]).json()
    assert report["judged"] == 0
    assert report["failed"] == 0, "no provider is a configuration state, not a crash"


# --- prompts ---------------------------------------------------------------
def test_prompt_versioning_rendering_and_ab(client, account, monkeypatch):
    fakes.install(monkeypatch)
    prompt = client.post("/v1/prompts", headers=account["headers"], json={"name": "reply"}).json()
    version = client.post(
        f"/v1/prompts/{prompt['id']}/versions",
        headers=account["headers"],
        json={
            "messages": [
                {"role": "system", "content": "You are {{role}}."},
                {"role": "user", "content": "{{question}}"},
            ],
            "commit_message": "v1",
        },
    ).json()
    assert version["version"] == 1

    run = client.post(
        f"/v1/prompts/{prompt['id']}/run",
        headers=account["headers"],
        json={"inputs": {"role": "support agent", "question": "Where is my refund?"}},
    ).json()
    assert "support agent" in str(run["rendered_messages"])
    assert run["output"]

    ab = client.post(
        f"/v1/prompts/{prompt['id']}/ab",
        headers=account["headers"],
        json={"inputs": {"role": "agent", "question": "hi"}},
    ).json()
    assert "a" in ab and "b" in ab


# --- demo & stream ---------------------------------------------------------
def test_sse_requires_credentials(client):
    response = client.get("/v1/stream")
    assert response.status_code == 401


def test_openapi_lists_the_documented_surface(client):
    schema = client.get("/openapi.json").json()
    for path in ("/v1/traces", "/v1/ingest", "/v1/spans", "/v1/metrics/summary", "/v1/stream"):
        assert path in schema["paths"]
