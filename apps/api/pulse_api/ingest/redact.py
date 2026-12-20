"""PII redaction applied *before* persistence.

Modes:
  off    — store everything untouched
  redact — replace matches with ``[redacted:<kind>]``
  hash   — replace matches with ``<kind>:<sha256 prefix>`` (stable, joinable)

Redaction is recursive over JSON-ish payloads with a depth and size guard so a
hostile 5 MB string cannot turn ingest into a CPU sink.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

MAX_DEPTH = 8
MAX_STRING = 200_000

PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b")),
    ("api_key", re.compile(r"\b(?:sk|pk|rk|gsk|xox[baprs])[-_][A-Za-z0-9_\-]{16,}\b")),
    ("bearer", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{12,}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]{20,}?-----END [A-Z ]*PRIVATE KEY-----")),
    ("card", re.compile(r"\b(?:\d[ -]*?){13,19}\b")),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("phone", re.compile(r"(?<![\w.])\+?\d[\d\s().\-]{7,16}\d(?![\w.])")),
)

COUNT_KEY = "pulse.redaction"


def _stable_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:12]


def redact_text(text: str, mode: str, hits: dict[str, int]) -> str:
    if mode == "off" or not text:
        return text
    if len(text) > MAX_STRING:
        text = text[:MAX_STRING] + "…[truncated]"
    out = text
    for kind, pattern in PATTERNS:
        def _sub(match: re.Match[str], kind: str = kind) -> str:
            hits[kind] = hits.get(kind, 0) + 1
            if mode == "hash":
                return f"<{kind}:{_stable_hash(match.group(0))}>"
            return f"[redacted:{kind}]"

        out = pattern.sub(_sub, out)
    return out


def redact_value(value: Any, mode: str, hits: dict[str, int], depth: int = 0) -> Any:
    if mode == "off" or depth > MAX_DEPTH:
        return value
    if isinstance(value, str):
        return redact_text(value, mode, hits)
    if isinstance(value, dict):
        return {k: redact_value(v, mode, hits, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_value(v, mode, hits, depth + 1) for v in value]
    return value


def redact_payload(payload: dict[str, Any] | None, mode: str) -> tuple[dict[str, Any] | None, dict[str, int]]:
    hits: dict[str, int] = {}
    if payload is None:
        return None, hits
    cleaned = redact_value(payload, mode, hits)
    return cleaned, hits


def scan(text: str) -> dict[str, int]:
    """Count matches without rewriting (used by the 'capture preview' endpoint)."""
    hits: dict[str, int] = {}
    if not text:
        return hits
    for kind, pattern in PATTERNS:
        n = len(pattern.findall(text))
        if n:
            hits[kind] = n
    return hits
