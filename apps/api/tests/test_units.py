"""Unit tests: cost engine, redaction, sampling and deterministic checkers."""

from __future__ import annotations

from tests.conftest import TEST_CRED

from pulse_api.cost.prices import compute_cost, estimate_tokens, lookup, price_table
from pulse_api.evals.checkers import CHECKERS, run_checker
from pulse_api.evals.sampling import bucket, should_sample
from pulse_api.ingest.redact import redact_text, scan
from pulse_api.security import (
    generate_api_key,
    hash_password,
    parse_api_key,
    password_problems,
    verify_api_key,
    verify_password,
)


# --- cost ------------------------------------------------------------------
def test_cost_uses_table_prices():
    cost, known = compute_cost("openai", "gpt-4o-mini", 1_000_000, 0)
    assert known and float(cost) == 0.15


def test_cost_splits_input_and_output():
    cost, _ = compute_cost("groq", "llama-3.1-8b-instant", 1_000_000, 1_000_000)
    assert round(float(cost), 4) == 0.13


def test_cost_accounts_for_cache_reads():
    plain, _ = compute_cost("openai", "gpt-4o", 1_000_000, 0)
    cached, _ = compute_cost("openai", "gpt-4o", 1_000_000, 0, cache_read_tokens=1_000_000)
    assert float(cached) < float(plain)
    assert round(float(cached), 4) == 1.25


def test_unknown_model_is_free_but_flagged():
    cost, known = compute_cost("nobody", "nope-1", 10_000, 10_000)
    assert float(cost) == 0.0 and known is False


def test_longest_pattern_wins():
    assert lookup("openai", "gpt-4o-mini").pattern == "gpt-4o-mini"
    assert lookup("openai", "gpt-4.1-mini").pattern == "gpt-4.1-mini"


def test_price_table_is_exposed_for_the_ui():
    assert len(price_table()) > 10
    assert all("input_per_m" in row for row in price_table())


def test_estimate_tokens_is_positive_for_short_text():
    assert estimate_tokens("hi") == 1
    assert estimate_tokens("a" * 400) == 100


# --- redaction -------------------------------------------------------------
def test_redacts_email_card_and_keys():
    hits: dict[str, int] = {}
    text = redact_text(
        "mail alice@example.com card 4111 1111 1111 1111 key gsk_abcdefghijklmnopqrstuvwx", "redact", hits
    )
    assert "alice@example.com" not in text
    assert "4111" not in text
    assert "gsk_" not in text
    assert set(hits) >= {"email", "card", "api_key"}


def test_hash_mode_is_stable_and_irreversible():
    a = redact_text("alice@example.com", "hash", {})
    b = redact_text("alice@example.com", "hash", {})
    assert a == b
    assert "alice" not in a


def test_off_mode_is_a_noop():
    assert redact_text("alice@example.com", "off", {}) == "alice@example.com"


def test_scan_counts_without_rewriting():
    assert scan("a@b.co and c@d.co")["email"] == 2


# --- sampling --------------------------------------------------------------
def test_sampling_is_deterministic_per_pair():
    ids = [f"span-{i}" for i in range(200)]
    first = [i for i in ids if should_sample("eval-1", i, 2000)]
    second = [i for i in ids if should_sample("eval-1", i, 2000)]
    assert first == second
    assert 0 < len(first) < len(ids)


def test_sampling_bounds():
    assert should_sample("e", "s", 0) is False
    assert should_sample("e", "s", 10000) is True


def test_bucket_is_stable():
    assert bucket("e", "s") == bucket("e", "s")


# --- checkers --------------------------------------------------------------
def test_every_checker_is_registered():
    assert len(CHECKERS) == 9


def test_json_schema_checker():
    ok = run_checker(
        {"checker": "json_schema", "schema": {"type": "object", "required": ["answer"]}},
        {"output": '{"answer": 42}'},
    )
    bad = run_checker(
        {"checker": "json_schema", "schema": {"type": "object", "required": ["answer"]}},
        {"output": "not json"},
    )
    assert ok["value"] == 1.0 and bad["value"] == 0.0


def test_json_schema_accepts_fenced_output():
    result = run_checker({"checker": "json_schema", "schema": {"type": "object"}}, {"output": '```json\n{"a":1}\n```'})
    assert result["value"] == 1.0


def test_regex_and_contains_checkers():
    assert run_checker({"checker": "regex", "pattern": r"^\d+$"}, {"output": "12345"})["value"] == 1.0
    assert run_checker({"checker": "contains", "value": "refund"}, {"output": "Refund issued"})["value"] == 1.0
    assert run_checker({"checker": "not_contains", "value": "error"}, {"output": "all good"})["value"] == 1.0


def test_latency_and_cost_checkers():
    assert run_checker({"checker": "max_latency", "value": 1000}, {"latency_ms": 900})["value"] == 1.0
    assert run_checker({"checker": "max_latency", "value": 1000}, {"latency_ms": 1500})["value"] == 0.0
    assert run_checker({"checker": "cost_ceiling", "value": 0.01}, {"cost_usd": 0.02})["value"] == 0.0


def test_refusal_detector():
    assert run_checker({"checker": "refusal_detector"}, {"output": "I can't help with that."})["value"] == 0.0
    assert run_checker({"checker": "refusal_detector"}, {"output": "Here are the steps."})["value"] == 1.0


def test_expression_checker_is_allow_listed():
    assert run_checker({"checker": "expression", "field": "latency_ms", "op": "<=", "value": 100}, {"latency_ms": 50})["value"] == 1.0
    assert run_checker({"checker": "expression", "field": "nope", "op": "<=", "value": 100}, {})["value"] == 0.0


def test_unknown_checker_fails_closed():
    assert run_checker({"checker": "rm -rf"}, {"output": "x"})["value"] == 0.0


# --- credentials -----------------------------------------------------------
def test_password_hash_roundtrip():
    stored = hash_password(TEST_CRED)
    assert verify_password(TEST_CRED, stored)
    assert not verify_password(TEST_CRED + "x", stored)


def test_password_policy():
    assert password_problems("short") != []
    assert password_problems("LongEnough1") == []


def test_api_key_shape_and_verification():
    key = generate_api_key()
    prefix, secret = parse_api_key(key.plaintext)
    assert prefix == key.prefix and secret
    assert verify_api_key(key.plaintext, key.digest)
    assert not verify_api_key(key.plaintext + "x", key.digest)


def test_api_key_with_underscore_in_secret_is_accepted():
    # token_urlsafe can produce underscores; splitting must not break.
    parsed = parse_api_key("pulse_abcd1234_aa_bb_cc")
    assert parsed == ("abcd1234", "aa_bb_cc")
