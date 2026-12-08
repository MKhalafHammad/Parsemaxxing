"""The client agents use: per-agent routing, egress, budgets and per-call records (design 7.6).

Agents name themselves (`agent="profiler"`) and never know the provider. For each call the
client takes the agent's primary provider, then its fallback only after an infrastructure error
and only if the data policy allows it. Bad output is retried on the primary (separate cap of 2,
design "Failure handling"), never on the fallback.
"""

import time
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, nullcontext
from typing import Any, Literal

from pydantic import BaseModel

from parsemaxxing.config import Settings
from parsemaxxing.llm.adapters import (
    BadOutput,
    InfraError,
    KeyOpener,
    Messages,
    ProviderError,
    adapter_for,
    build_sdk_client,
)
from parsemaxxing.llm.types import AGENTS, AgentId, Assignment, Mode, Provider, Usage

BAD_OUTPUT_RETRIES = 2
# Models may reason before they answer (a one-word reply used ~300 output tokens, lab Q1), so
# caps need headroom on top of the expected JSON.
DEFAULT_MAX_TOKENS = 8192
V1_PROVIDER_ID = "default"


class TokenCeilingExceeded(RuntimeError):
    pass


class CostCeilingExceeded(TokenCeilingExceeded):
    """A subclass, so every handler of the token ceiling also ends the run on cost."""


class EgressRefused(RuntimeError):
    pass


class Call(BaseModel):
    """One model call, for the ledger and the budgets (no prompt, no reply)."""

    agent: AgentId
    provider: str
    model: str
    mode: Mode
    usage: Usage
    latency_ms: int
    outcome: Literal["ok", "bad_output", "infra_error", "provider_error"]


def allowed(provider: Provider, hosted_allowed: bool) -> bool:
    return provider.hosting == "on_prem" or hosted_allowed


def egress(
    hosted_allowed: bool, providers: Iterable[Provider], assignments: Iterable[Assignment]
) -> str | None:
    """Why a job may not start under its data policy, or None. Checks each agent's primary; a
    fallback the policy forbids is simply never used."""
    by_id = {p.id: p for p in providers}
    for a in assignments:
        p = by_id.get(a.primary)
        if p is None:
            return f"agent {a.agent}: provider {a.primary} is not registered"
        if not allowed(p, hosted_allowed):
            return (
                f"agent {a.agent}: provider {p.id} is hosted and this data policy allows only "
                "on-prem providers"
            )
    return None


def v1_provider(settings: Settings, timeout: float = 120) -> Provider:
    """The single provider from the v1 `llm` settings group, used when none is registered.
    Hosted, since nothing says otherwise (fail safe)."""
    return Provider(
        id=V1_PROVIDER_ID,
        name="Default (llm settings)",
        kind="openai_compatible",
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        hosting="hosted",
        timeout_s=timeout,
        api_key_secret="llm_api_key",  # noqa: S106  # nosec B106 - the secret name, not a key
    )


class LLMClient:
    def __init__(
        self,
        settings: Settings,
        client: Any = None,
        timeout: float = 120,
        *,
        providers: list[Provider] | None = None,
        assignments: list[Assignment] | None = None,
        hosted_allowed: bool = True,
        cost_ceiling_usd: float | None = None,
        open_key: KeyOpener | None = None,
        sdk_clients: dict[str, Any] | None = None,
    ):
        """No providers: the v1 provider from `settings` serves every agent (`client` is its
        SDK client, for tests). `open_key(api_key_secret)` opens a key from the vault, by
        default `settings.secrets.use`; it is called only to build an SDK client."""
        if not providers:
            providers = [v1_provider(settings, timeout)]
            assignments = [Assignment(agent=a, primary=V1_PROVIDER_ID) for a in AGENTS]
        self.providers = {p.id: p for p in providers}
        self.assignments = {a.agent: a for a in assignments or []}
        self.hosted_allowed = hosted_allowed
        self.model = providers[0].model  # v1 callers read it
        self.ceiling = settings.run_token_ceiling
        # default: the `run` group's run_cost_cap_usd (identity, Phase 16)
        self.cost_ceiling = (
            cost_ceiling_usd
            if cost_ceiling_usd is not None
            else getattr(settings, "run_cost_cap_usd", None)
        )
        self.used, self.cost = 0, 0.0
        # Worker hooks: guard(provider) wraps each model call (kill switch, daily budgets, the
        # global and per-provider LLM slots); on_usage gets the tokens of each call, on_call its
        # full record (cost, provider).
        self.guard: Callable[[Provider], AbstractContextManager] = nullcontext
        self.on_usage: Callable[[int], None] = lambda n: None
        self.on_call: Callable[[Call], None] = lambda c: None
        self._open_key = open_key or settings.secrets.use
        self._sdk = dict(sdk_clients or {})
        if client is not None:
            self._sdk[providers[0].id] = client
        self._client = self._sdk.get(providers[0].id)  # tests inspect the fake's requests

    def __repr__(self) -> str:
        return f"LLMClient(providers={sorted(self.providers)})"

    def structured[T: BaseModel](
        self,
        system: str,
        user: str,
        schema: type[T],
        max_tokens: int = DEFAULT_MAX_TOKENS,
        *,
        agent: AgentId,
    ) -> T:
        """One schema-validated answer, or BadOutput after the retry cap."""
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        problem = ""
        for _ in range(1 + BAD_OUTPUT_RETRIES):
            try:
                return self._routed(agent, schema, messages, max_tokens)
            except BadOutput as e:
                problem = str(e)
        raise BadOutput(problem)

    def _route(self, agent: AgentId) -> list[Provider]:
        a = self.assignments.get(agent)
        if a is None or a.primary not in self.providers:
            raise EgressRefused(f"agent {agent}: no provider assigned")
        primary = self.providers[a.primary]
        if not allowed(primary, self.hosted_allowed):
            raise EgressRefused(f"agent {agent}: provider {primary.id} is hosted; policy forbids")
        fallback = self.providers.get(a.fallback or "")
        ok = fallback is not None and allowed(fallback, self.hosted_allowed)
        return [primary, fallback] if ok else [primary]  # type: ignore[list-item]

    def _routed[T: BaseModel](
        self, agent: AgentId, schema: type[T], messages: Messages, max_tokens: int
    ) -> T:
        route = self._route(agent)
        for i, provider in enumerate(route):
            if self.used >= self.ceiling:
                raise TokenCeilingExceeded(f"run token ceiling {self.ceiling} reached")
            if self.cost_ceiling is not None and self.cost >= self.cost_ceiling:
                raise CostCeilingExceeded(f"run cost ceiling {self.cost_ceiling} USD reached")
            adapter = adapter_for(provider, self._sdk_client(provider))
            outgoing = self._outgoing(provider, messages)
            start = time.monotonic()
            try:
                with self.guard(provider):
                    obj, usage = adapter.complete(schema, outgoing, max_tokens)
            except BadOutput as e:
                self._record(agent, provider, e.usage, start, "bad_output")
                raise
            except InfraError:
                self._record(agent, provider, Usage(), start, "infra_error")
                if i + 1 < len(route):
                    continue
                raise
            except ProviderError:
                self._record(agent, provider, Usage(), start, "provider_error")
                raise
            self._record(agent, provider, usage, start, "ok")
            return obj
        raise AssertionError("unreachable")  # the loop returns or raises

    def _outgoing(self, provider: Provider, messages: Messages) -> Messages:
        """The masking choke point: every message bound for a provider passes here.
        shortcut: the masker lands in Phase 21; until then this enforces egress only (hosted
        and not allowed is refused, fail closed) and passes allowed data through unchanged."""
        if not allowed(provider, self.hosted_allowed):
            raise EgressRefused(f"provider {provider.id} is hosted; policy forbids")
        return messages

    def _sdk_client(self, provider: Provider) -> Any:
        if provider.id not in self._sdk:
            self._sdk[provider.id] = build_sdk_client(provider, self._open_key)
        return self._sdk[provider.id]

    def _record(
        self, agent: AgentId, provider: Provider, usage: Usage, start: float, outcome: str
    ) -> None:
        self.used += usage.tokens
        self.cost += usage.cost_usd
        mode = (provider.probe and provider.probe.mode) or "json_schema"
        call = Call(
            agent=agent,
            provider=provider.id,
            model=provider.model,
            mode=mode,
            usage=usage,
            latency_ms=int((time.monotonic() - start) * 1000),
            outcome=outcome,  # type: ignore[arg-type]
        )
        if usage.tokens:
            self.on_usage(usage.tokens)
        self.on_call(call)
