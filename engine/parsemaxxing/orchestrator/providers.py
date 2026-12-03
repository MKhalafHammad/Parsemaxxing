"""The LLM provider registry and agent assignments in PostgreSQL (migration 010, design 7.6),
and the model client the worker builds from them.

Rows hold provider config and the vault id of the key, never the key. With no registered
provider the v1 provider from the `llm` settings group serves every agent.
"""

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager

import psycopg
from psycopg.types.json import Jsonb

from parsemaxxing.config import V1_ENVIRONMENT, Settings
from parsemaxxing.environments.store import job_scopes
from parsemaxxing.llm import AGENTS, Assignment, LLMClient, Provider, allowed, v1_provider
from parsemaxxing.llm.client import V1_PROVIDER_ID
from parsemaxxing.secrets import Kek, Vault
from parsemaxxing.settings import PLATFORM, DataPolicySettings, Scope, SettingsService

# Agents a run calls today; router and drift_analyst land in later phases.
BUILT = ("profiler", "index_time", "extraction", "cim_mapper")
CONFIG_EXCLUDE = {"id", "api_key_secret", "probe"}


def key_name(provider_id: str) -> str:
    """The provider key's vault secret name (platform scope)."""
    return f"llm_provider_{provider_id}"


def rows(conn: psycopg.Connection) -> list[dict]:
    return conn.execute(
        "SELECT p.*, s.updated_at AS key_updated_at FROM llm_providers p"
        " LEFT JOIN secrets s ON s.id = p.api_key_secret AND s.environment = ''"
        " AND s.client = '' ORDER BY p.id"
    ).fetchall()


ROW = "SELECT * FROM llm_providers WHERE id = %s"
ROW_LOCKED = ROW + " FOR SHARE"


def row(conn: psycopg.Connection, provider_id: str, lock: bool = False) -> dict | None:
    sql = ROW_LOCKED if lock else ROW
    return conn.execute(sql, (provider_id,)).fetchone()


def to_provider(r: Mapping) -> Provider:
    return Provider(
        id=r["id"],
        **r["config"],
        api_key_secret=str(r["api_key_secret"]) if r["api_key_secret"] else None,
        probe=r["probe"],
    )


def config_of(p: Provider) -> Jsonb:
    return Jsonb(p.model_dump(mode="json", exclude=CONFIG_EXCLUDE))


def assignment_rows(conn: psycopg.Connection) -> list[dict]:
    return conn.execute("SELECT * FROM llm_assignments ORDER BY agent").fetchall()


V1_HTTP = (
    "The default provider uses http://. Register it as an on-prem provider in Settings → LLM"
    " providers and agents, or use https"
)


def v1_problem(settings: Settings) -> str | None:
    """Why the v1 provider cannot be built: it is hosted (never relabelled automatically), and a
    hosted provider needs https."""
    return V1_HTTP if str(settings.llm_base_url).lower().startswith("http://") else None


def effective(
    conn: psycopg.Connection, settings: Settings
) -> tuple[list[Provider], list[Assignment]]:
    """The registry's providers and assignments, or the v1 provider for every agent."""
    providers = [to_provider(r) for r in rows(conn)]
    if not providers:
        if problem := v1_problem(settings):
            raise ValueError(problem)
        v1 = [Assignment(agent=a, primary=V1_PROVIDER_ID) for a in AGENTS]
        return [v1_provider(settings)], v1
    assignments = [
        Assignment(agent=a["agent"], primary=a["primary_provider"], fallback=a["fallback_provider"])
        for a in assignment_rows(conn)
    ]
    return providers, assignments


def policy_scopes(conn: psycopg.Connection) -> list[Scope]:
    """The platform and every environment or client with its own data policy row."""
    found = conn.execute(
        "SELECT environment, client FROM settings_groups WHERE grp = 'data_policy'"
        " AND environment <> '' ORDER BY environment, client"
    ).fetchall()
    return [PLATFORM, *(Scope(r["environment"], r["client"]) for r in found)]


def forbidding_scopes(
    conn: psycopg.Connection, environ: Mapping[str, str], scopes: list[Scope] | None = None
) -> list[Scope]:
    """Of `scopes` (default: every scope with a stored data policy), those forbidding hosted
    models."""
    svc = SettingsService(conn, environ)
    return [
        s
        for s in (policy_scopes(conn) if scopes is None else scopes)
        if not svc.get(DataPolicySettings, s).hosted_models_allowed
    ]


def egress_scopes(conn: psycopg.Connection, sandbox: str, customer: str | None) -> list[Scope]:
    """The data-policy scopes that govern a job. With a customer: the platform, the sandbox and
    every environment (and shared-environment client) of that customer. Without one the job's
    data is not attributed to anyone, so every stored scope counts (fail closed, as Phase 16;
    appsec P17-H2)."""
    return job_scopes(conn, sandbox, customer) if customer else policy_scopes(conn)


def hosted_allowed(
    conn: psycopg.Connection,
    environ: Mapping[str, str],
    sandbox: str = V1_ENVIRONMENT,
    customer: str | None = None,
) -> bool:
    """A job may use hosted models only if every scope in `egress_scopes` allows them."""
    return not forbidding_scopes(conn, environ, egress_scopes(conn, sandbox, customer))


def scope_label(scope: Scope) -> str:
    if scope.client:
        return f"the data policy of client {scope.client} in {scope.environment}"
    return (
        f"the data policy of environment {scope.environment}"
        if scope.environment
        else ("the platform data policy")
    )


def hosted_refusal(agent: str, provider: str, scope: Scope) -> str:
    return (
        f"agent {agent}: provider {provider} is hosted, and hosted models are not allowed by"
        f" {scope_label(scope)}. Allow them in Settings → Data policies, or assign an on-prem"
        " provider"
    )


def start_refusal(
    conn: psycopg.Connection,
    settings: Settings,
    environ: Mapping[str, str],
    sandbox: str = V1_ENVIRONMENT,
    customer: str | None = None,
) -> str | None:
    """Why a job may not start, or None: a built agent without a provider, a hosted provider
    the data policy forbids, or a provider that would be used without a passing test.
    Checked at run creation and again when a worker claims the job."""
    if not rows(conn) and (problem := v1_problem(settings)):
        return problem
    providers, assignments = effective(conn, settings)
    by_id = {p.id: p for p in providers}
    have = {a.agent: a for a in assignments}
    if missing := [a for a in BUILT if a not in have]:
        return f"agent {missing[0]}: no provider assigned. Assign one in Settings → LLM providers"
    # the same decision the client enforces at its choke point; the scopes name the refusal
    forbidding = (
        []
        if hosted_allowed(conn, environ, sandbox, customer)
        else forbidding_scopes(conn, environ, egress_scopes(conn, sandbox, customer))
    )
    for agent in BUILT:
        a = have[agent]
        primary = by_id.get(a.primary)
        if primary is None:
            return f"agent {agent}: provider {a.primary} is not registered"
        if not allowed(primary, not forbidding):
            return hosted_refusal(agent, primary.id, forbidding[0])
        for p in (primary, by_id.get(a.fallback or "")):
            usable = p is not None and allowed(p, not forbidding)
            if usable and p.id != V1_PROVIDER_ID and not (p.probe and p.probe.ok):
                return (
                    f"agent {agent}: provider {p.id} has not passed a test. Test it in"
                    " Settings → LLM providers"
                )
    return None


def hosted_in_use(conn: psycopg.Connection, settings: Settings) -> list[tuple[str, str]]:
    """(agent, provider) for every built agent whose assigned provider is hosted."""
    if not rows(conn) and v1_problem(settings):
        return [(a, V1_PROVIDER_ID) for a in BUILT]  # the v1 provider is hosted
    providers, assignments = effective(conn, settings)
    hosted = {p.id for p in providers if p.hosting == "hosted"}
    return [
        (a.agent, pid)
        for a in assignments
        if a.agent in BUILT
        for pid in (a.primary, a.fallback)
        if pid in hosted
    ]


def key_opener(settings: Settings, kek: Callable[[], Kek]) -> Callable:
    """open_key for LLMClient and probe: the v1 key by name (its variable or the vault), a
    registry key by its vault id at platform scope."""

    @contextmanager
    def open_key(ref: str) -> Iterator[str]:
        if ref == "llm_api_key":
            with settings.secrets.use(ref) as value:
                yield value
            return
        from parsemaxxing.ledger import store as db

        with db.connect(settings.dsn) as conn, Vault(conn, kek()).use(ref, PLATFORM) as p:
            yield p.text()

    return open_key


def client(
    conn: psycopg.Connection,
    settings: Settings,
    environ: Mapping[str, str],
    kek: Callable[[], Kek],
    sandbox: str = V1_ENVIRONMENT,
    customer: str | None = None,
) -> LLMClient:
    """The client for one job: its egress decision comes from the job's own scopes."""
    providers, assignments = effective(conn, settings)
    return LLMClient(
        settings,
        providers=providers,
        assignments=assignments,
        hosted_allowed=hosted_allowed(conn, environ, sandbox, customer),
        cost_ceiling_usd=settings.run_cost_cap_usd,
        open_key=key_opener(settings, kek),
    )
