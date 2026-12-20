"""Deterministic evaluators. Free, repeatable, and safe to run on every span.

Every checker returns the same shape so scores are uniform:

    {"value": float, "label": str, "explanation": str}

Config examples::

    {"checker": "json_schema", "schema": {"type": "object", "required": ["answer"]}}
    {"checker": "regex", "pattern": "^\\\\d+$"}
    {"checker": "max_latency", "value": 2000}
    {"checker": "refusal_detector"}
    {"checker": "expression", "field": "cost_usd", "op": "<=", "value": 0.01}
"""

from __future__ import annotations

import json
import re
from typing import Any

CHECKERS = (
    "json_schema",
    "regex",
    "contains",
    "not_contains",
    "max_latency",
    "cost_ceiling",
    "refusal_detector",
    "exact_match",
    "expression",
)

REFUSAL_PATTERNS = (
    "i can't help with that",
    "i cannot help with that",
    "i'm unable to",
    "i am unable to",
    "as an ai language model",
    "i won't be able to",
)

TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "number": (int, float),
    "integer": int,
    "boolean": bool,
    "null": type(None),
}


def _result(passed: bool, explanation: str, label: str | None = None) -> dict[str, Any]:
    return {
        "value": 1.0 if passed else 0.0,
        "label": label or ("pass" if passed else "fail"),
        "explanation": explanation[:1000],
    }


def _validate(node: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Minimal JSON-schema subset: type, required, properties, items, enum."""
    problems: list[str] = []
    expected = schema.get("type")
    if expected and expected in TYPES and not isinstance(node, TYPES[expected]):
        problems.append(f"{path}: expected {expected}, got {type(node).__name__}")
        return problems
    if "enum" in schema and node not in schema["enum"]:
        problems.append(f"{path}: {node!r} not in enum")
    if isinstance(node, dict):
        for key in schema.get("required", []):
            if key not in node:
                problems.append(f"{path}: missing required '{key}'")
        for key, sub in (schema.get("properties") or {}).items():
            if key in node:
                problems.extend(_validate(node[key], sub, f"{path}.{key}"))
    if isinstance(node, list) and "items" in schema:
        for index, item in enumerate(node[:50]):
            problems.extend(_validate(item, schema["items"], f"{path}[{index}]"))
    return problems


def _parse_output(output: Any) -> Any:
    if isinstance(output, (dict, list)):
        return output
    if not isinstance(output, str):
        return output
    text = output.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?|```$", "", text).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return output


def run_checker(config: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    """Evaluate one deterministic checker against a span context."""
    name = str(config.get("checker", "")).strip()
    output = ctx.get("output")
    text = output if isinstance(output, str) else json.dumps(output, default=str)

    if name == "json_schema":
        parsed = _parse_output(output)
        if not isinstance(parsed, (dict, list)):
            return _result(False, "Output is not valid JSON")
        problems = _validate(parsed, config.get("schema") or {})
        return _result(not problems, "Valid JSON" if not problems else "; ".join(problems[:5]))

    if name == "regex":
        pattern = config.get("pattern", "")
        try:
            matched = bool(re.search(pattern, text))
        except re.error as exc:
            return _result(False, f"Invalid regex: {exc}")
        return _result(matched, f"Pattern {pattern!r} {'matched' if matched else 'did not match'}")

    if name in ("contains", "not_contains"):
        needle = str(config.get("value", ""))
        found = needle.lower() in text.lower()
        passed = found if name == "contains" else not found
        return _result(
            passed,
            f"{'Found' if found else 'Did not find'} {needle!r}" + ("" if passed else " (unexpected)"),
        )

    if name == "max_latency":
        limit = float(config.get("value", 2000))
        actual = float(ctx.get("latency_ms") or 0)
        return _result(actual <= limit, f"Latency {actual:.0f}ms vs limit {limit:.0f}ms")

    if name == "cost_ceiling":
        limit = float(config.get("value", 0.01))
        actual = float(ctx.get("cost_usd") or 0)
        return _result(actual <= limit, f"Cost ${actual:.6f} vs ceiling ${limit:.6f}")

    if name == "refusal_detector":
        lowered = text.lower()
        hit = next((p for p in REFUSAL_PATTERNS if p in lowered), None)
        return _result(
            hit is None,
            "No refusal detected" if hit is None else f"Refusal phrase detected: {hit!r}",
            label="not_refusal" if hit is None else "refusal",
        )

    if name == "exact_match":
        expected = config.get("value")
        passed = str(output).strip() == str(expected).strip()
        return _result(passed, f"{'Matched' if passed else 'Did not match'} expected output")

    if name == "expression":
        field = str(config.get("field", "latency_ms"))
        op = str(config.get("op", "<="))
        target = config.get("value")
        actual = ctx.get(field)
        if actual is None:
            return _result(False, f"Field '{field}' is not present")
        try:
            actual_f, target_f = float(actual), float(target)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return _result(False, f"Cannot compare {field}={actual!r} with {target!r}")
        ops = {
            "<": actual_f < target_f,
            "<=": actual_f <= target_f,
            ">": actual_f > target_f,
            ">=": actual_f >= target_f,
            "==": actual_f == target_f,
            "!=": actual_f != target_f,
        }
        passed = ops.get(op, False)
        return _result(passed, f"{field}={actual_f:g} {op} {target_f:g} is {passed}")

    return _result(False, f"Unknown checker '{name}'")
