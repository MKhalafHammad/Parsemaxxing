"""Capability probe ("Test", design 7.6): which structured-output mode a provider supports.

A tiny call with a strict schema per mode, in order (`json_schema`, `tool_call`, `json_mode`),
stopping at the first that works. A provider must pass before it can be assigned.
"""

import time
from typing import Any, Literal

from pydantic import BaseModel

from parsemaxxing.llm.adapters import (
    BadOutput,
    InfraError,
    KeyOpener,
    ProviderError,
    adapter_for,
    build_sdk_client,
    safe_error,
)
from parsemaxxing.llm.types import MODES, ModeTry, ProbeResult, Provider, Usage

# Room for models that reason before answering (lab Q1: 50 tokens was too few).
PROBE_TOKENS = 512
MESSAGES = [
    {"role": "system", "content": "You are a connectivity test. Answer in the requested form."},
    {"role": "user", "content": 'Set status to "ok" and number to 7.'},
]


class ProbeReply(BaseModel):
    status: Literal["ok"]
    number: int


def probe(provider: Provider, open_key: KeyOpener, client: Any = None) -> ProbeResult:
    # No SDK retries: a Test click stays bounded at 3 modes x timeout (appsec L7).
    client = client if client is not None else build_sdk_client(provider, open_key, retries=0)
    adapter = adapter_for(provider, client)
    tries: list[ModeTry] = []
    total, latency = Usage(), 0
    for mode in MODES:
        start = time.monotonic()
        try:
            _, usage = adapter.complete(ProbeReply, MESSAGES, PROBE_TOKENS, mode=mode)
        except BadOutput as e:
            usage, error = e.usage, f"BadOutput: {e}"
        except (InfraError, ProviderError) as e:
            usage, error = Usage(), str(e)
        except Exception as e:  # noqa: BLE001 - an SDK quirk must not crash the Test button
            usage, error = Usage(), safe_error(e)
        else:
            error = None
        latency = int((time.monotonic() - start) * 1000)
        total = Usage(
            input_tokens=total.input_tokens + usage.input_tokens,
            output_tokens=total.output_tokens + usage.output_tokens,
            cost_usd=total.cost_usd + usage.cost_usd,
        )
        tries.append(ModeTry(mode=mode, ok=error is None, error=error))
        if error is None:
            return ProbeResult(ok=True, mode=mode, tries=tries, latency_ms=latency, usage=total)
    return ProbeResult(ok=False, mode=None, tries=tries, latency_ms=latency, usage=total)
