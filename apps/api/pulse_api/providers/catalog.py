"""Provider catalogue.

One table describing every provider PULSE can talk to: how to reach it, which
environment variable carries its credential, whether it is a cloud API or a
local runtime, and which protocol it speaks.

Adding a provider is a row here, not a code change — unless it speaks a protocol
that is not OpenAI-compatible, in which case it gets an adapter module
(``anthropic``, ``gemini`` and ``ollama`` are the three non-OpenAI shapes).
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    label: str
    protocol: str                    # openai | anthropic | gemini | ollama
    kind: str                        # cloud | local
    default_base_url: str
    credential_env: str = ""         # empty = no credential required
    docs: str = ""
    default_models: tuple[str, ...] = ()
    capabilities: frozenset[str] = field(default_factory=lambda: frozenset({"chat", "stream"}))
    notes: str = ""


PROVIDERS: tuple[ProviderSpec, ...] = (
    # ---- local runtimes: no credential, resolved by probing the socket ----
    ProviderSpec(
        id="ollama",
        label="Ollama (local)",
        protocol="ollama",
        kind="local",
        default_base_url="http://127.0.0.1:11434",
        docs="https://ollama.com",
        default_models=("llama3.1", "qwen2.5", "mistral"),
        capabilities=frozenset({"chat", "stream", "discovery", "embeddings"}),
        notes="Discovers the models you have pulled via GET /api/tags.",
    ),
    ProviderSpec(
        id="lmstudio",
        label="LM Studio (local)",
        protocol="openai",
        kind="local",
        default_base_url="http://127.0.0.1:1234/v1",
        docs="https://lmstudio.ai",
        capabilities=frozenset({"chat", "stream", "discovery"}),
        notes="OpenAI-compatible server; models come from GET /v1/models.",
    ),
    ProviderSpec(
        id="vllm",
        label="vLLM (local)",
        protocol="openai",
        kind="local",
        default_base_url="http://127.0.0.1:8000/v1",
        docs="https://docs.vllm.ai",
        capabilities=frozenset({"chat", "stream", "discovery"}),
        notes="Point PULSE_VLLM_BASE_URL at your server.",
    ),
    ProviderSpec(
        id="llamacpp",
        label="llama.cpp server (local)",
        protocol="openai",
        kind="local",
        default_base_url="http://127.0.0.1:8081/v1",
        docs="https://github.com/ggml-org/llama.cpp",
        capabilities=frozenset({"chat", "stream", "discovery"}),
        notes="llama-server exposes an OpenAI-compatible surface.",
    ),
    # ---- cloud APIs ----
    ProviderSpec(
        id="groq",
        label="Groq",
        protocol="openai",
        kind="cloud",
        default_base_url="https://api.groq.com/openai/v1",
        credential_env="PULSE_GROQ_API_KEY",
        docs="https://console.groq.com",
        default_models=("llama-3.1-8b-instant", "llama-3.3-70b-versatile"),
        capabilities=frozenset({"chat", "stream", "discovery"}),
    ),
    ProviderSpec(
        id="openai",
        label="OpenAI",
        protocol="openai",
        kind="cloud",
        default_base_url="https://api.openai.com/v1",
        credential_env="PULSE_OPENAI_API_KEY",
        docs="https://platform.openai.com",
        default_models=("gpt-4o-mini", "gpt-4.1-mini", "gpt-4.1"),
        capabilities=frozenset({"chat", "stream", "discovery", "embeddings", "tools"}),
    ),
    ProviderSpec(
        id="anthropic",
        label="Anthropic",
        protocol="anthropic",
        kind="cloud",
        default_base_url="https://api.anthropic.com/v1",
        credential_env="PULSE_ANTHROPIC_API_KEY",
        docs="https://docs.anthropic.com",
        default_models=("claude-3-5-haiku-20241022", "claude-sonnet-4-20250514"),
        capabilities=frozenset({"chat", "stream", "discovery"}),
        notes="Native Messages API, not the OpenAI shim.",
    ),
    ProviderSpec(
        id="google",
        label="Google Gemini",
        protocol="gemini",
        kind="cloud",
        default_base_url="https://generativelanguage.googleapis.com/v1beta",
        credential_env="PULSE_GOOGLE_API_KEY",
        docs="https://ai.google.dev",
        default_models=("gemini-2.0-flash", "gemini-2.5-flash", "gemini-2.5-pro"),
        capabilities=frozenset({"chat", "stream", "discovery"}),
        notes="Native generateContent / streamGenerateContent.",
    ),
    ProviderSpec(
        id="mistral",
        label="Mistral",
        protocol="openai",
        kind="cloud",
        default_base_url="https://api.mistral.ai/v1",
        credential_env="PULSE_MISTRAL_API_KEY",
        docs="https://console.mistral.ai",
        default_models=("mistral-small-latest", "mistral-large-latest"),
        capabilities=frozenset({"chat", "stream", "discovery", "embeddings"}),
    ),
    ProviderSpec(
        id="together",
        label="Together AI",
        protocol="openai",
        kind="cloud",
        default_base_url="https://api.together.xyz/v1",
        credential_env="PULSE_TOGETHER_API_KEY",
        docs="https://api.together.ai",
        capabilities=frozenset({"chat", "stream", "discovery"}),
    ),
    ProviderSpec(
        id="openrouter",
        label="OpenRouter",
        protocol="openai",
        kind="cloud",
        default_base_url="https://openrouter.ai/api/v1",
        credential_env="PULSE_OPENROUTER_API_KEY",
        docs="https://openrouter.ai/docs",
        capabilities=frozenset({"chat", "stream", "discovery"}),
        notes="One credential, many upstream models.",
    ),
    ProviderSpec(
        id="deepseek",
        label="DeepSeek",
        protocol="openai",
        kind="cloud",
        default_base_url="https://api.deepseek.com/v1",
        credential_env="PULSE_DEEPSEEK_API_KEY",
        docs="https://platform.deepseek.com",
        default_models=("deepseek-chat", "deepseek-reasoner"),
        capabilities=frozenset({"chat", "stream"}),
    ),
    ProviderSpec(
        id="xai",
        label="xAI Grok",
        protocol="openai",
        kind="cloud",
        default_base_url="https://api.x.ai/v1",
        credential_env="PULSE_XAI_API_KEY",
        docs="https://docs.x.ai",
        default_models=("grok-2-latest",),
        capabilities=frozenset({"chat", "stream"}),
    ),
    ProviderSpec(
        id="cerebras",
        label="Cerebras",
        protocol="openai",
        kind="cloud",
        default_base_url="https://api.cerebras.ai/v1",
        credential_env="PULSE_CEREBRAS_API_KEY",
        docs="https://inference-docs.cerebras.ai",
        capabilities=frozenset({"chat", "stream"}),
    ),
    ProviderSpec(
        id="fireworks",
        label="Fireworks AI",
        protocol="openai",
        kind="cloud",
        default_base_url="https://api.fireworks.ai/inference/v1",
        credential_env="PULSE_FIREWORKS_API_KEY",
        docs="https://docs.fireworks.ai",
        capabilities=frozenset({"chat", "stream"}),
    ),
    ProviderSpec(
        id="azure",
        label="Azure OpenAI",
        protocol="azure",
        kind="cloud",
        default_base_url="https://YOUR-RESOURCE.openai.azure.com",
        credential_env="PULSE_AZURE_API_KEY",
        docs="https://learn.microsoft.com/azure/ai-services/openai",
        capabilities=frozenset({"chat", "stream"}),
        notes="Requires PULSE_AZURE_BASE_URL, PULSE_AZURE_DEPLOYMENT and PULSE_AZURE_API_VERSION.",
    ),
    ProviderSpec(
        id="custom",
        label="Custom OpenAI-compatible",
        protocol="openai",
        kind="local",
        default_base_url="",
        credential_env="PULSE_CUSTOM_API_KEY",
        docs="",
        capabilities=frozenset({"chat", "stream", "discovery"}),
        notes="Set PULSE_CUSTOM_BASE_URL to any OpenAI-compatible endpoint.",
    ),
    # ---- deterministic, always available ----
    ProviderSpec(
        id="mock",
        label="Deterministic mock",
        protocol="mock",
        kind="local",
        default_base_url="",
        default_models=("mock-small", "mock-large", "mock-judge"),
        capabilities=frozenset({"chat", "stream", "judge"}),
        notes="No credentials, no network. Every span it produces is labelled.",
    ),
)

BY_ID: dict[str, ProviderSpec] = {spec.id: spec for spec in PROVIDERS}


def get(provider_id: str) -> ProviderSpec | None:
    return BY_ID.get(provider_id)


def cloud() -> tuple[ProviderSpec, ...]:
    return tuple(spec for spec in PROVIDERS if spec.kind == "cloud")


def local() -> tuple[ProviderSpec, ...]:
    return tuple(spec for spec in PROVIDERS if spec.kind == "local" and spec.id != "mock")
