"""Provider registry types (design 7.6). Config objects only: no key, no I/O."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from parsemaxxing.settings.groups import Url

Kind = Literal["openai_compatible", "azure_openai", "anthropic"]
Hosting = Literal["hosted", "on_prem"]
Mode = Literal["json_schema", "tool_call", "json_mode"]
AgentId = Literal["profiler", "index_time", "extraction", "cim_mapper", "router", "drift_analyst"]
AGENTS: tuple[AgentId, ...] = AgentId.__args__  # type: ignore[attr-defined]
MODES: tuple[Mode, ...] = Mode.__args__  # type: ignore[attr-defined]  # probe order


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Usage(_Closed):
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class ModeTry(_Closed):
    mode: Mode
    ok: bool
    error: str | None = None  # error class and HTTP status only, never the response body


class ProbeResult(_Closed):
    ok: bool
    mode: Mode | None  # the first mode that worked; the client uses it for this provider
    tries: list[ModeTry]
    latency_ms: int
    usage: Usage


class Provider(_Closed):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")
    name: str = Field(min_length=1, max_length=100)
    kind: Kind
    preset: str | None = None
    base_url: Url
    model: str = Field(min_length=1, max_length=200)
    azure_deployment: str | None = Field(None, min_length=1, max_length=200)
    azure_api_version: str | None = Field(None, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[a-z-]*$")
    hosting: Hosting = "hosted"  # fail safe: unknown means hosted
    timeout_s: float = Field(120, gt=0, le=900)
    concurrency: int = Field(2, ge=1, le=64)
    context_window: int | None = Field(None, ge=1)
    max_output_tokens: int | None = Field(None, ge=1)
    price_in_per_mtok: float = Field(0, ge=0)  # USD per million tokens
    price_out_per_mtok: float = Field(0, ge=0)
    api_key_secret: str | None = None  # vault secret name or id, never the key itself
    probe: ProbeResult | None = None

    @model_validator(mode="after")
    def _azure_fields(self) -> "Provider":
        azure = self.kind == "azure_openai"
        if azure and not (self.azure_deployment and self.azure_api_version):
            raise ValueError("azure_openai needs azure_deployment and azure_api_version")
        if not azure and (self.azure_deployment or self.azure_api_version):
            raise ValueError("azure_deployment and azure_api_version are for azure_openai only")
        if self.hosting == "hosted" and self.base_url.scheme == "http":
            # The key and the samples would cross the network in clear (appsec M2).
            raise ValueError("a hosted provider needs an https base URL; http is for on_prem only")
        return self

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (
            input_tokens * self.price_in_per_mtok + output_tokens * self.price_out_per_mtok
        ) / 1e6


class Assignment(_Closed):
    agent: AgentId
    primary: str
    fallback: str | None = None
