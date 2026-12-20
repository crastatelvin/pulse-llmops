"""Deterministic judge sampling.

A span is *always* in or out of a sample for a given evaluator, because the
decision is a pure function of ``(evaluator_id, span_id)``. That makes samplers
auditable and reproducible: re-running the worker produces the same set, and a
reviewer can verify any individual decision.

The technique matches what Langfuse does with SHA-256 sampling and it is the
reason we do not use ``random()`` here.
"""

from __future__ import annotations

import hashlib

BASIS_POINTS = 10_000


def bucket(evaluator_id: str, span_id: str) -> int:
    digest = hashlib.sha256(f"{evaluator_id}:{span_id}".encode()).digest()
    return int.from_bytes(digest[:4], "big") % BASIS_POINTS


def should_sample(evaluator_id: str, span_id: str, sampling_bp: int) -> bool:
    """``sampling_bp`` is basis points: 10000 = everything, 100 = 1%."""
    if sampling_bp <= 0:
        return False
    if sampling_bp >= BASIS_POINTS:
        return True
    return bucket(evaluator_id, span_id) < sampling_bp


def sample_rate_pct(sampling_bp: int) -> float:
    return round(sampling_bp / BASIS_POINTS * 100, 2)
