# llm

Provider-neutral model client (design 7.6). Agents call `LLMClient.structured(system, user, Schema, agent="profiler")` and never know which provider answers. No database, no routes, no settings: the engine loads providers and assignments and passes them in.

## What it does

- **Providers** (`types.Provider`): kind (`openai_compatible`, `azure_openai`, `anthropic`), base URL, model, Azure deployment and API version, `hosted` or `on_prem` (default `hosted`, fail safe), timeout, concurrency, context window, max output tokens, prices in USD per million tokens, the vault secret name of the key (never the key), and the last probe result. `presets.PRESETS` holds the form defaults.
- **Routing**: each agent (`profiler`, `index_time`, `extraction`, `cim_mapper`, `router`, `drift_analyst`) has an `Assignment` with a primary and an optional fallback. The fallback is used only after an `InfraError` and only if the data policy allows it. `BadOutput` is retried on the primary (cap of 2) and never falls back; `ProviderError` (key, model or request refused) is raised for the admin to fix.
- **Egress**: `egress(hosted_allowed, providers, assignments)` returns a refusal reason naming agent and provider, or None; the orchestrator calls it before starting a job. Inside the client, `_outgoing` is the one choke point every message passes before a call: it refuses a hosted provider the policy forbids (fail closed). The masker plugs in there in Phase 21; until then allowed data passes unchanged.
- **Budgets**: per-run token ceiling (`TokenCeilingExceeded`) and optional cost ceiling (`CostCeilingExceeded`, a subclass). The worker's `guard(provider)` hook (kill switch, daily budgets, global and per-provider slots) wraps every call to every provider. `on_usage(tokens)` and `on_call(Call)` (agent, provider, model, mode, tokens, cost, latency, outcome; no prompt) fire after each call, failed ones included.
- **Probe**: `probe(provider, open_key)` makes a tiny strict-schema call per mode (`json_schema`, `tool_call`, `json_mode` with validation), stops at the first that works and returns a `ProbeResult` (each try with error class and HTTP status only, chosen mode, latency, usage). The adapter uses the probe's mode; with no probe, `json_schema`.
- **Keys**: opened through the injected `open_key(api_key_secret)` context manager (default `settings.secrets.use`) only to build the SDK client, lazily at first use. Error messages carry the error class and status, never the response body, and SDK exceptions are not chained.
- **v1**: with no registered provider, `LLMClient(settings)` builds one `openai_compatible`, hosted provider from the `llm` settings group (`v1_provider`) and assigns it to every agent.

## Interface

```python
adapter_for(provider, sdk_client).complete(schema, messages, budget, mode=None) -> (obj, Usage)
LLMClient(settings, client=None, timeout=120, *, providers=None, assignments=None,
          hosted_allowed=True, cost_ceiling_usd=None, open_key=None, sdk_clients=None)
LLMClient.structured(system, user, schema, max_tokens=8192, *, agent) -> obj
egress(hosted_allowed, providers, assignments) -> str | None
probe(provider, open_key, client=None) -> ProbeResult
build_sdk_client(provider, open_key) -> SDK client
```

## Adding a provider kind

1. Add the kind to `types.Kind` and, if useful, a preset in `presets.py`.
2. Write an adapter in `adapters.py` (subclass `_Adapter`, implement `_call` for the three modes, return text, cut-off flag and token counts) and map the SDK's exceptions in `classify` (connection, timeout, 408, 409, 429, 5xx are infra; everything else is a provider error).
3. Build its SDK client in `_sdk`, passing every value explicitly so the SDK never reads its environment variables.
4. Add recorded-fixture tests in `engine/tests/llm/`.
