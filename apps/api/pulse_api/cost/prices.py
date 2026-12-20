"""Model price table (USD per 1M tokens) and the cost engine.

Prices are effective-dated and kept in one place so a change is reviewable. They
are *our* best-known list prices — never trusted from the client. Client-reported
cost is stored separately as ``reported_cost_usd`` for reconciliation.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

PER_MILLION = Decimal(1_000_000)
MONEY = Decimal("0.00000001")


@dataclass(frozen=True)
class Price:
    pattern: str
    provider: str
    input: Decimal
    output: Decimal
    cache_read: Decimal = Decimal(0)
    cache_write: Decimal = Decimal(0)
    effective: str = "2026-01-01"


def _p(pattern: str, provider: str, i: str, o: str, cr: str = "0", cw: str = "0", eff: str = "2026-01-01") -> Price:
    return Price(pattern, provider, Decimal(i), Decimal(o), Decimal(cr), Decimal(cw), eff)


PRICES: tuple[Price, ...] = (
    # Groq
    _p("llama-3.1-8b-instant", "groq", "0.05", "0.08", eff="2025-06-01"),
    _p("llama-3.3-70b-versatile", "groq", "0.59", "0.79", eff="2025-06-01"),
    _p("llama-3.1-70b-versatile", "groq", "0.59", "0.79", eff="2025-06-01"),
    _p("openai/gpt-oss-20b", "groq", "0.10", "0.50", eff="2025-09-01"),
    _p("openai/gpt-oss-120b", "groq", "0.15", "0.75", eff="2025-09-01"),
    _p("mixtral-8x7b-32768", "groq", "0.24", "0.24", eff="2025-06-01"),
    # OpenAI
    _p("gpt-4o-mini", "openai", "0.15", "0.60", "0.075", eff="2025-01-01"),
    _p("gpt-4o", "openai", "2.50", "10.00", "1.25", eff="2025-01-01"),
    _p("gpt-4.1-mini", "openai", "0.40", "1.60", "0.10", eff="2025-04-14"),
    _p("gpt-4.1-nano", "openai", "0.10", "0.40", "0.025", eff="2025-04-14"),
    _p("gpt-4.1", "openai", "2.00", "8.00", "0.50", eff="2025-04-14"),
    _p("o4-mini", "openai", "1.10", "4.40", "0.275", eff="2025-04-16"),
    _p("text-embedding-3-small", "openai", "0.02", "0", eff="2025-01-01"),
    # Anthropic
    _p("claude-3-5-haiku", "anthropic", "0.80", "4.00", "0.08", "1.00", eff="2025-02-01"),
    _p("claude-3-5-sonnet", "anthropic", "3.00", "15.00", "0.30", "3.75", eff="2025-02-01"),
    _p("claude-sonnet-4", "anthropic", "3.00", "15.00", "0.30", "3.75", eff="2025-05-22"),
    _p("claude-opus-4", "anthropic", "15.00", "75.00", "1.50", "18.75", eff="2025-05-22"),
    # Google
    _p("gemini-2.0-flash", "google", "0.10", "0.40", "0.025", eff="2025-02-01"),
    _p("gemini-2.5-flash", "google", "0.30", "2.50", "0.075", eff="2025-06-01"),
    _p("gemini-2.5-pro", "google", "1.25", "10.00", "0.31", eff="2025-06-01"),
    # Mistral
    _p("mistral-small", "mistral", "0.10", "0.30", eff="2025-05-01"),
    _p("mistral-medium", "mistral", "0.40", "2.00", eff="2025-05-01"),
    _p("mistral-large", "mistral", "2.00", "6.00", eff="2025-05-01"),
    _p("codestral", "mistral", "0.30", "0.90", eff="2025-05-01"),
    # DeepSeek
    _p("deepseek-chat", "deepseek", "0.27", "1.10", "0.07", eff="2025-02-01"),
    _p("deepseek-reasoner", "deepseek", "0.55", "2.19", "0.14", eff="2025-02-01"),
    # xAI
    _p("grok-4", "xai", "3.00", "15.00", eff="2025-07-01"),
    _p("grok-3-mini", "xai", "0.30", "0.50", eff="2025-04-01"),
    _p("grok-3", "xai", "3.00", "15.00", eff="2025-04-01"),
    _p("grok-2", "xai", "2.00", "10.00", eff="2025-01-01"),
    # Together / OpenRouter style open-weight names
    _p("qwen2.5-72b", "together", "1.20", "1.20", eff="2025-03-01"),
    _p("qwen3-235b", "together", "0.20", "0.60", eff="2025-07-01"),
    _p("llama-3.3-70b", "together", "0.88", "0.88", eff="2025-03-01"),
    _p("llama-3.1-405b", "together", "3.50", "3.50", eff="2025-03-01"),
    _p("mixtral-8x22b", "together", "1.20", "1.20", eff="2025-03-01"),
    # Gemini aliases without the version suffix
    _p("gemini-2.0-flash-lite", "google", "0.075", "0.30", eff="2025-02-01"),
    _p("gemini-1.5-flash", "google", "0.075", "0.30", eff="2025-01-01"),
    _p("gemini-1.5-pro", "google", "1.25", "5.00", eff="2025-01-01"),
    # Cerebras / Fireworks hosted open weights
    _p("llama3.1-8b", "cerebras", "0.10", "0.10", eff="2025-03-01"),
    _p("llama-3.3-70b", "cerebras", "0.85", "1.20", eff="2025-03-01"),
    # Deterministic and self-hosted runtimes are free: the electricity is yours.
    _p("mock", "mock", "0", "0"),
)

# Providers whose cost is genuinely zero to the caller (self-hosted / local).
LOCAL_PROVIDERS = frozenset({"mock", "ollama", "lmstudio", "vllm", "llamacpp", "custom"})

UNKNOWN = Price("<unknown>", "unknown", Decimal(0), Decimal(0), Decimal(0), Decimal(0), "")


def lookup(provider: str | None, model: str | None) -> Price | None:
    """Longest-pattern match, provider-biased when the provider is known."""
    if not model:
        return None
    model_l = model.lower()
    provider_l = (provider or "").lower()
    candidates = [p for p in PRICES if p.pattern in model_l]
    if not candidates:
        return None
    if provider_l:
        same = [p for p in candidates if p.provider == provider_l]
        if same:
            candidates = same
    return max(candidates, key=lambda p: len(p.pattern))


def compute_cost(
    provider: str | None,
    model: str | None,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> tuple[Decimal, bool]:
    """Return ``(cost_usd, known_price)``.

    ``cache_read_tokens`` and ``cache_write_tokens`` are subtracted from the
    billable input where they overlap, because providers report them separately.
    """
    if (provider or "").lower() in LOCAL_PROVIDERS:
        return Decimal(0).quantize(MONEY), True

    price = lookup(provider, model)
    if price is None:
        return Decimal(0).quantize(MONEY), False

    billable_input = max(0, int(input_tokens) - int(cache_read_tokens) - int(cache_write_tokens))
    cost = (
        Decimal(billable_input) * price.input / PER_MILLION
        + Decimal(int(output_tokens)) * price.output / PER_MILLION
        + Decimal(int(cache_read_tokens)) * price.cache_read / PER_MILLION
        + Decimal(int(cache_write_tokens)) * price.cache_write / PER_MILLION
    )
    return cost.quantize(MONEY, rounding=ROUND_HALF_UP), True


def price_table() -> list[dict]:
    return [
        {
            "pattern": p.pattern,
            "provider": p.provider,
            "input_per_m": float(p.input),
            "output_per_m": float(p.output),
            "cache_read_per_m": float(p.cache_read),
            "cache_write_per_m": float(p.cache_write),
            "effective": p.effective,
        }
        for p in PRICES
    ]


def estimate_tokens(text: str) -> int:
    """Cheap token estimate for previews only (≈4 chars/token).

    Real accounting always prefers provider-reported usage; this is used for the
    playground's pre-flight cost preview and is labelled as an estimate there.
    """
    if not text:
        return 0
    return max(1, len(text) // 4)
