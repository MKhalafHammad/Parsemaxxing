# Parsemaxxing

**Start parsemaxxing your logs.** · [parsemaxxing.com](https://parsemaxxing.com)

From raw sample logs to a tested, CIM-compliant Splunk add-on, verified by Splunk rather than by the model.

[![CI](https://github.com/MKhalafHammad/Parsemaxxing/actions/workflows/ci.yml/badge.svg)](https://github.com/MKhalafHammad/Parsemaxxing/actions/workflows/ci.yml)
[![License: PolyForm Shield 1.0.0](https://img.shields.io/badge/license-PolyForm%20Shield%201.0.0-blue.svg)](LICENSE)

- **Setup:** [step-by-step guide](docs/setup.md)
- **Status:** the v1 feature set is built; the multi-environment platform (v2) is being built phase by phase ([docs/build-plan.md](docs/build-plan.md)). Anything not built is marked **planned**.
- **Do not expose the platform beyond localhost yet.** Sign-in with roles, MFA and API tokens (Phase 13) and LDAP (Phase 14) are built but still in review. `make up` refuses a non-loopback `HTTPS_BIND` unless you set `PMX_ALLOW_UNAUTHENTICATED_NETWORK=yes` to accept the risk. Keep every port on `127.0.0.1` until Phases 12 to 14 are reviewed and merged.

![Parsemaxxing run workspace](docs/img/run-workspace.png)

## The problem

Every new log source in a SOC needs a Splunk parser: line breaking, timestamps, field extractions and CIM mapping. Writing and testing `props.conf` and `transforms.conf` by hand takes hours per source, and an index-time mistake corrupts data permanently.

## What Parsemaxxing does

You upload a sample log. A team of agents (Muse Spark today) writes the Splunk add-on (TA) one stage at a time. Every attempt is deployed to a real Splunk and checked on every event by fixed searches. When a check fails, the agent gets the evidence and tries again. When everything passes, a human reviews raw vs parsed events and approves. The result is `TA-parsemaxxing-<vendor>-<product>.tgz`.

**Agents propose, code acts, Splunk judges:**

- **Agents propose.** They only reason and return schema-checked config. They never deploy.
- **Code acts.** A deterministic orchestrator gates every proposal through guardrails, then deploys and ingests.
- **Splunk judges.** A Validator of fixed SPL, with no AI, decides pass or fail. Agents never grade themselves.

```mermaid
flowchart TB
    LOG[/"Sample log"/] --> PROF["<b>Profiler</b> agent<br/>format, timestamp, fields, CIM targets"]
    PROF --> REV{{"Human: profile review"}}
    REV --> AGENT

    subgraph LOOP["Stage loop"]
        direction LR
        AGENT["<b>Stage agent</b> (Muse Spark)<br/>Index-time, then Extraction,<br/>then CIM mapper:<br/>proposes config"]
        GATE["<b>Guardrail gate</b><br/>code: allowlisted keys,<br/>regex and scope checks"]
        DEPLOY["<b>Deploy + ingest</b><br/>code: test copy of the<br/>add-on, pmx_test index"]
        VAL["<b>Validator</b><br/>Splunk: fixed SPL<br/>checks, no AI"]
        AGENT --> GATE
        GATE -- "allowed" --> DEPLOY --> VAL
        GATE -. "blocked + reason" .-> AGENT
        VAL -. "fail + evidence" .-> AGENT
    end

    VAL -- "all three stages pass" --> APPROVE{{"Human: approve the exact package (SHA-256)"}}
    APPROVE --> TA[/"TA-parsemaxxing-#lt;vendor#gt;-#lt;product#gt;.tgz"/]
```

Each stage gets at most 5 attempts within a token and time budget; if it runs out, the run stops with an honest report.

### Architecture today

The web UI talks only to the backend. Agents reason and may search read-only; every write to Splunk goes through orchestrator code and the guardrail gate.

```mermaid
flowchart TB
    UI["<b>Web UI</b> (Next.js)<br/>upload · live activity · profile review · approve / reject"]
    subgraph backend["Backend (FastAPI)"]
        direction TB
        ORCH["<b>Orchestrator</b> (deterministic code)<br/>worker pool · one state machine per job<br/>routes each failure to the owning agent"]
        DB[("Jobs + ledger<br/>PostgreSQL")]
        agents["<b>Muse Spark agents</b> (propose only)<br/>Profiler · Index-time · Extraction · CIM mapper"]
        subgraph actions["Orchestrator-only actions"]
            direction LR
            GATE[Guardrail gate] --> BUILD["TA builder ·<br/>deploy · ingest"] --> VAL["Validator<br/>fixed SPL, no AI"]
        end
        ORCH <--> DB
        ORCH --> agents
        ORCH --> actions
    end
    SPLUNK["<b>Splunk Enterprise</b> (standalone)<br/>TA-parsemaxxing-* apps · pmx_* test index<br/>REST :8089, scoped tokens"]
    LLM["Meta Model API<br/>or self-hosted Muse Spark Open"]
    UI <-->|"HTTP + server-sent events"| ORCH
    agents -->|"model calls"| LLM
    agents -.->|"read-only search"| SPLUNK
    actions -->|"deploy · ingest · validate"| SPLUNK
```

More in [docs/design.md](docs/design.md): the [run states](docs/design.md#orchestrator-state-machine), the [agents' context and tools](docs/design.md#ai-agent-architecture), validation and guardrails.

## Splunk topologies and customer models

Parsemaxxing targets Splunk Enterprise 10.2 and later, on-prem only (no Splunk Cloud).

| Topology or model | Status |
| --- | --- |
| One standalone Splunk Enterprise, used both to test and to promote | **Built** |
| A standalone **sandbox** for every test, separate from production environments | **Built** (Phase 17, in review): the v1 Splunk is the sandbox `lab`, and each production environment names its sandbox. Only `lab` runs jobs today; other sandboxes can be registered and tested |
| Production environments: standalone, distributed, indexer cluster, search head cluster, heavy forwarders, deployment server | Partly built (Phase 17, in review): registered, topology discovered from one search head and confirmed node by node, each node's connection tested (version, roles, capabilities, token expiry). Delivery planned (Phase 18) |
| Delivery to search heads (search-time settings) and heavy forwarders (index-time settings); indexers are never a target | Planned (Phase 18) |
| **Dedicated** environment: one customer's own Splunk | **Built** (Phase 17, in review) as a registered environment with its own nodes, credentials and data policy |
| **MSP shared** environment: one Splunk serving several customers (for example `acme`, `globex`), each isolated by its own indexes (`cus_acme_*`) and heavy forwarders | Partly built (Phase 17, in review): customers, index allowlists from a `<client>` pattern (overlaps and shared indexes refused), heavy forwarders and deployment servers owned by one customer, and the tenant base-search helper. No production search uses the helper yet (the first ones come with Phases 18 and 21) |
| Delivery modes per environment: `handoff` (Parsemaxxing stages the package and gives the commands) or `managed` (Parsemaxxing pushes over REST and a restricted SSH relay) | Planned (Phase 18) |

## Features

Built is what the code does today; the full list is in [docs/features.md](docs/features.md) and the phases in [docs/build-plan.md](docs/build-plan.md).

| Feature | Status |
| --- | --- |
| The full loop on JSON, key=value, syslog and CSV logs: Profiler, Index-time, Extraction and CIM mapping (Authentication, Network_Traffic, Web), each attempt checked in Splunk | **Built** |
| Just the log: no answer key needed; every time and value is checked against its own raw line, and the run asks a human for the timezone when the timestamps carry none | **Built** |
| Guardrails with an adversarial test suite: allowlisted keys and values, no index rerouting or data dropping, regex backtracking tests, logs treated as data | **Built** |
| Parallel jobs on a PostgreSQL queue, with budgets and a kill switch | **Built** |
| Web UI: live run workspace, raw vs parsed, approval bound to the package's SHA-256, TA registry | **Built** |
| Parser updates: find what broke with no model call, patch only that, keep every version for rollback | **Built** |
| One-command setup (`make up`) that starts and prepares its own Splunk | **Built** |
| Hardened Docker runtime, settings service, encrypted secrets vault, ledger hash chain, encrypted database backups | **Built** (Phase 12, in review); settings screens built in Phase 15 (in review) |
| Sign-in with `viewer` and `admin` roles, TOTP MFA, API tokens, audit log; CLI changes through the API | **Built** (Phase 13, in review) |
| LDAP sign-in: LDAPS or StartTLS, directory groups mapped to `viewer` or `admin`, local break-glass admins | **Built** (Phase 14, in review); AD nested groups tested against a mock only |
| App shell with navigation, search, "Needs you", a first-run setup wizard, settings screens and light and dark themes | **Built** (Phase 15, in review); the customer and environment switcher reads the environments since Phase 17 |
| Any LLM provider and model (OpenAI-compatible, Azure OpenAI, Anthropic), chosen per agent, with a capability test, costs and budgets | **Built** (Phase 16, in review); hosted models are off by default until masking (Phase 21); since Phase 17 a run's data policy comes from its customer's environments |
| Customers, environments and topology detection | **Built** (Phase 17, in review): environment list and pages, add-environment wizard, discovery, connection tests, write-only credentials, the service-account role script, handoff-only environments. Scheduled tests and per-environment export and import were cut |
| Add-on version control: view, download, compare and revert any version | **Built** (Phase 17b, in review): every version's package in a write-once store checked on every read, file viewer, compare any two versions, download with SHA256SUMS, deprecate, revert on the sandbox, a masked regression set kept with each version when it passes. Revert on a production environment and compare with installed are planned (Phase 18) |
| CIM library per CIM version, automatic data model selection, per-version Splunk spec keys, more log formats | **Built** (Phase 17c, in review): upload `Splunk_SA_CIM` 6.3.0 to below 9.0.0 (read in memory, nothing run), exact-version match per environment, local-changes check, install on the sandbox with a confirmed SHA-256; data model chosen by the CIM mapper within code bounds from value profiles; unknown Splunk settings blocked per version once a spec bundle is uploaded or collected; syslog with a payload, CEF, LEEF, XML (through `defusedxml`), multi-line text and JSON, W3C, CSV, delimited, fixed-width, UTF-16 and Latin-1 ([docs/formats.md](docs/formats.md)). Until an admin uploads the sandbox's CIM version, runs use the bundled catalog (three models) with a warning |
| Deployment pipeline: plans per topology, approval, delivery, verification, rollback | Planned (Phase 18) |
| Analytics on runs, add-ons, failures, cost and quality | Planned (Phase 19) |
| Knowledge base (offline retrieval of Splunk specs and admin-imported docs) | Planned (Phase 20) |
| Discovery of sourcetypes that need a parser, with masking and 30-day real-log retention | Planned (Phase 21) |
| Overlay fixes for existing add-ons | Planned (Phase 21b) |
| Drift monitoring with automatic update jobs | Planned (Phase 22) |
| Routing for shared syslog feeds | Planned (Phase 23) |

### Target architecture (planned)

```mermaid
flowchart TB
    UI["Web UI (Next.js)<br/>app shell, role-aware screens"]
    subgraph engine["Engine (FastAPI)"]
        AUTH[Auth + RBAC<br/>local, LDAP]
        SET[Settings service<br/>+ secrets vault]
        ORCH[Orchestrator + workers<br/>build, update, drift, discovery jobs]
        AG[Agents propose only]
        LLMC[LLM client<br/>provider adapters, masking, budgets]
        KB[Knowledge base<br/>retrieval by code]
        GATE[Guardrail gate] --> VAL[Validator, fixed SPL]
        DEP[Deployment pipeline<br/>plans, approval, delivery, verify, rollback]
    end
    DB[("PostgreSQL<br/>jobs, ledger, registry, users,<br/>settings, encrypted secrets, pgvector")]
    SBX["Sandbox Splunk (standalone)<br/>test identity, pmx_ test index"]
    PROD["Production environments<br/>search heads, heavy forwarders,<br/>deployment servers; indexers read-only"]
    RELAY[Restricted SSH relay]
    LLM[LLM providers<br/>hosted or on-prem]
    UI --> engine
    engine <--> DB
    LLMC --> LLM
    ORCH --> SBX
    DEP --> PROD
    DEP --> RELAY --> PROD
    ORCH -.->|read-only discovery, drift| PROD
```

## Setup

```bash
git clone https://github.com/MKhalafHammad/Parsemaxxing.git && cd Parsemaxxing
make env                  # create .env and passwords; it ends with a reminder to set your key
# set LLM_API_KEY in .env (read its Splunk licence lines); copy the CIM .tgz into lab/
make up                   # start and prepare Splunk, PostgreSQL, engine and UI
make setup-token          # a one-time token; open http://localhost:3000, create the admin, enrol MFA
```

Every step, from installing Docker to approving your first add-on, is in **[docs/setup.md](docs/setup.md)**. Setup takes about 15 minutes, most of it Splunk's first start.

## Models used today

| Model | Used for |
| --- | --- |
| Muse Spark (`muse-spark-1.3`) via the Meta Model API | All agent reasoning: profiling, index-time settings, field extraction, CIM mapping |
| Muse Spark Open, or any self-hosted model | **On-prem mode:** registered as an `on_prem` provider, so logs never leave your network |

Models are set only in **Settings → LLM providers and agents** (a provider per agent, keys in the vault) or, with no provider registered, through the `llm` settings or `LLM_BASE_URL`, `LLM_MODEL` and `LLM_API_KEY`; never in code. **Hosted models are off by default:** before the first run, allow them in **Settings → Data policies** (synthetic logs only) or register an on-prem provider ([docs/setup.md](docs/setup.md#llm-providers-and-the-data-policy)).

## Security

- **Do not upload real production logs to a hosted model.** Use the synthetic generator, mask your data, or use on-prem mode. Masking before any hosted model and deleting real logs 30 days after a job ends at most are planned (Phase 21). Since Phase 17b, the samples kept with an add-on version are masked first and kept only when no unmasked token remains.
- Agents cannot deploy; test deploys use separate names and `pmx_*` indexes only; every port is bound to `127.0.0.1`.
- Every API route needs a session or an API token, with `viewer` and `admin` roles and MFA required for admins (Phase 13, in review); directory users sign in over LDAPS or StartTLS only (Phase 14, in review). Keep the platform on localhost until Phases 12 to 14 are reviewed and merged.
- The v2 security baseline (OWASP Top 10:2025, OWASP Top 10 for LLM Applications 2025, OWASP Top 10 for Agentic Applications 2026, and more) maps each control to code, test and status: [docs/security-baseline.md](docs/security-baseline.md). Threat model: [docs/threat-model.md](docs/threat-model.md).
- Report vulnerabilities privately: [SECURITY.md](SECURITY.md).

## Limitations

- Runs, tests and promotion still use one standalone Splunk Enterprise, the sandbox `lab`. Production environments can be registered and tested but receive nothing yet (Phase 18), so a revert installs an older version on the sandbox only; no Splunk Cloud; no `inputs.conf`.
- Every CIM data model needs its `Splunk_SA_CIM` package uploaded first (Environments → CIM library); without it a run uses the bundled test catalog of three models (Authentication, Network_Traffic, Web) and says so. CSV, W3C and delimited logs use search-time field extraction until lab question Q20 is answered, and the format fixtures have not yet been run against the lab Splunk.
- Without an answer key, code proves every time and value, but not meaning: a wrongly stated timezone, or a value mapped to the wrong but allowed CIM value, passes the checks. The approval report lists those decisions for the human who approves.
- The platform is for localhost only until Phases 12 to 14 are reviewed and merged. Directory users cannot create API tokens; the CLI needs a token from a local account. Safari needs the `https` profile, because it does not keep the `__Host-` session cookie on plain `http://localhost`.
- `make first-run`, the `demo/` scripts and the CLI need an admin API token in `PARSEMAXXING_API_TOKEN` ([docs/setup.md](docs/setup.md)).
- Runtime settings live in the settings store and vault and are changed under **Settings**; `.env` values still win as read-only overrides. A run's data policy is checked at the platform, its sandbox and every environment of its customer. A run without a customer is refused while any stored policy forbids hosted models.

## Documentation

| Document | What it covers |
| --- | --- |
| [docs/setup.md](docs/setup.md) | Prerequisites, step-by-step setup, configuration, CLI, tests, troubleshooting |
| [docs/features.md](docs/features.md) | Every feature, built or planned |
| [docs/design.md](docs/design.md) | Architecture, agents, validation, guardrails (source of truth) |
| [docs/build-plan.md](docs/build-plan.md) | Phases and their status |
| [docs/threat-model.md](docs/threat-model.md) | Threats, mitigations and residual risks |
| [docs/security-baseline.md](docs/security-baseline.md) | Security controls per OWASP id, with code, test and status |
| [docs/lab-findings.md](docs/lab-findings.md) | What was verified against the real model API and Splunk |
| [docs/formats.md](docs/formats.md) | Log formats: detection, approach, Validator rules and fixtures per format |
| [docs/knowledge-sources.md](docs/knowledge-sources.md) | Which Splunk manuals to download for the knowledge base (planned, Phase 20) |
| [docs/build-log.md](docs/build-log.md) | What was built in each phase, with test results |
| [demo/](demo/README.md) | Repeatable scenario scripts |

## History

First built during the Meta Global AI Developer Hackathon, October–November 2026, and first released as Parsewright: [v1.0.0](https://github.com/MKhalafHammad/Parsemaxxing/tree/v1.0.0).

## Trademarks

Splunk, Splunk Enterprise and Splunkbase are trademarks or registered trademarks of Splunk LLC in the United States and other countries. Meta is a trademark of Meta Platforms, Inc. Parsemaxxing is an independent project; it is not affiliated with, sponsored or endorsed by Splunk or Cisco. No Splunk software is included in this repository, only the CIM field names and allowed values the Validator checks against (`engine/parsemaxxing/cim_spec/`), as published in Splunk's CIM documentation: `make up` pulls the official `splunk/splunk` image, whose license you accept in `.env`, and you download the CIM add-on yourself.

## Licence

Parsemaxxing is source-available, not open source. Versions up to and including v1.0.0 (released as Parsewright) are under the MIT License and stay that way. Everything after v1.0.0, including v2, is under the [PolyForm Shield License 1.0.0](LICENSE): you may use, change and run it for any purpose, including inside your company or as an MSSP serving your own clients, but not to offer a product or service that competes with it, paid or free. Add-ons it generates for you are yours. The name and logo are covered by [TRADEMARKS.md](TRADEMARKS.md), and third-party components keep their own licences ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).

© 2026 Mohamed K. Hammad. See [NOTICE](NOTICE).
