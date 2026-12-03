"""Provider-neutral LLM client (design 7.6). See README.md for the interface."""

from parsemaxxing.llm.adapters import (
    BadOutput,
    InfraError,
    ProviderError,
    adapter_for,
    build_sdk_client,
    strict_schema,
)
from parsemaxxing.llm.client import (
    BAD_OUTPUT_RETRIES,
    DEFAULT_MAX_TOKENS,
    Call,
    CostCeilingExceeded,
    EgressRefused,
    LLMClient,
    TokenCeilingExceeded,
    allowed,
    egress,
    v1_provider,
)
from parsemaxxing.llm.presets import PRESETS, Preset
from parsemaxxing.llm.probe import probe
from parsemaxxing.llm.types import (
    AGENTS,
    MODES,
    AgentId,
    Assignment,
    ModeTry,
    ProbeResult,
    Provider,
    Usage,
)

__all__ = [
    "AGENTS",
    "BAD_OUTPUT_RETRIES",
    "DEFAULT_MAX_TOKENS",
    "MODES",
    "PRESETS",
    "AgentId",
    "Assignment",
    "BadOutput",
    "Call",
    "CostCeilingExceeded",
    "EgressRefused",
    "InfraError",
    "LLMClient",
    "ModeTry",
    "Preset",
    "ProbeResult",
    "Provider",
    "ProviderError",
    "TokenCeilingExceeded",
    "Usage",
    "adapter_for",
    "allowed",
    "build_sdk_client",
    "egress",
    "probe",
    "strict_schema",
    "v1_provider",
]
