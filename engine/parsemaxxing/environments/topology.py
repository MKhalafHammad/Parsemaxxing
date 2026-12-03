"""Topology auto-discovery from one entry node (design 7.1). Read-only; nothing is stored.

Reads server/info, server/roles, the SHC member list and deployer setting, the indexer cluster
manager and its peers, distributed search peers and deployment server clients where the token
can read them. Every proposal names where it came from; an admin confirms each one before it is
added. URLs reported by Splunk are untrusted: they are shape-checked here and every node is
SSRF-checked again when it is tested.
"""

from dataclasses import dataclass, field

from parsemaxxing.environments import connectivity, net
from parsemaxxing.environments.connectivity import NodeError, Transport

# Splunk server role names -> Parsemaxxing node roles (nodes.roles).
ROLE_MAP = {
    "search_head": "search_head",
    "cluster_search_head": "search_head",
    "shc_member": "shc_member",
    "shc_captain": "shc_member",
    "shc_deployer": "shc_deployer",
    "cluster_master": "cluster_manager",
    "cluster_manager": "cluster_manager",
    "indexer": "indexer",
    "cluster_slave": "indexer",
    "cluster_peer": "indexer",
    "heavyweight_forwarder": "heavy_forwarder",
    "deployment_server": "deployment_server",
}
CLUSTER = {"shc_member", "shc_deployer", "cluster_manager"}


class DiscoveryError(ValueError):
    """The entry node could not be read; the message is written for a person."""


@dataclass
class ProposedNode:
    host: str
    management_url: str
    roles: list[str] = field(default_factory=list)
    source: str = ""


def map_roles(splunk_roles: list) -> list[str]:
    """Splunk's role list -> node roles. A search head that also indexes, outside any cluster,
    is a standalone. shortcut: heuristic until the Q13 probe records role lists per shape."""
    roles = {ROLE_MAP[r] for r in splunk_roles if isinstance(r, str) and r in ROLE_MAP}
    if "shc_member" in roles:
        roles.add("search_head")
    if {"search_head", "indexer"} <= roles and not roles & CLUSTER:
        roles -= {"search_head", "indexer"}
        roles.add("standalone")
    return sorted(roles)


def _uri(value: object) -> str | None:
    """https://host:port from a Splunk-reported mgmt URI or host:port pair, else None."""
    text = str(value or "").strip()
    if text and "://" not in text:
        text = f"https://{text}"
    try:
        host, port = net.split_url(text)
    except net.UnsafeUrl:
        return None
    return net.normalise(host, port)


def _add(found: dict, url: str | None, roles: list[str], source: str) -> None:
    if not url or not roles:
        return
    host, _ = net.split_url(url)
    node = found.setdefault(host, ProposedNode(host, url))
    node.roles = sorted(set(node.roles) | set(roles))
    if source not in node.source.split(", "):
        node.source = f"{node.source}, {source}" if node.source else source


def _hf_client(content: dict) -> bool:
    """A deployment client that reports a full Splunk Enterprise package. shortcut: field names
    are not lab-proven (Q14); unknown or universal forwarder clients are never proposed."""
    hint = " ".join(str(content.get(k) or "") for k in ("package", "packageType")).lower()
    return bool(hint) and "universal" not in hint and ("enterprise" in hint or hint == "splunk")


def discover(
    url: str,
    token: str,
    verify_tls: bool = True,
    ca_pem: str | None = None,
    transport: Transport | None = None,
) -> list[ProposedNode]:
    """Proposed nodes, the entry node first. Raises DiscoveryError if the entry node cannot be
    reached or the token is refused."""
    steps: list[dict] = []
    transport = transport or Transport()
    transport.start()
    try:
        session = connectivity.connect(url, token, verify_tls, ca_pem, transport, steps)
        if session is None:
            raise DiscoveryError(steps[-1]["detail"])
        status, _ = session.get("authentication/current-context")
        if status != 200:
            raise DiscoveryError(
                "the token was refused"
                if status in (401, 403)
                else f"unexpected answer (HTTP {status})"
            )
        return _read(session, net.normalise(*net.split_url(url)))
    except NodeError as e:
        raise DiscoveryError(e.detail) from None


def _read(session: connectivity.Session, entry_url: str) -> list[ProposedNode]:
    found: dict[str, ProposedNode] = {}
    info = (session.content("server/info") or [{}])[0]
    role_rows = session.content("server/roles")
    own = (role_rows[0].get("role_list") if role_rows else None) or info.get("server_roles") or []
    _add(
        found,
        entry_url,
        map_roles(own if isinstance(own, list) else []) or ["search_head"],
        "this node",
    )

    for endpoint in ("shcluster/member/members", "shcluster/captain/members"):
        for c in session.content(endpoint):
            _add(found, _uri(c.get("mgmt_uri")), ["search_head", "shc_member"], "SHC member list")
    for c in session.content("shcluster/config"):
        _add(found, _uri(c.get("conf_deploy_fetch_url")), ["shc_deployer"], "SHC deployer setting")
    for c in session.content("cluster/config"):
        manager = c.get("manager_uri") or c.get("master_uri")
        if manager and str(manager) != "?":
            _add(found, _uri(manager), ["cluster_manager"], "indexer cluster setting")
    for endpoint in ("cluster/manager/peers", "cluster/master/peers"):
        for c in session.content(endpoint):
            _add(found, _uri(c.get("host_port_pair")), ["indexer"], "cluster manager peer list")
    for e in session.entries("search/distributed/peers"):
        c = e.get("content") or {}
        roles = map_roles(c.get("server_roles") or []) or ["indexer"]
        _add(found, _uri(e.get("name")), roles, "distributed search peers")
    for c in session.content("deployment/server/clients"):
        if _hf_client(c):
            host = c.get("dns") or c.get("hostname")
            _add(
                found,
                _uri(f"{host}:{net.DEFAULT_PORT}" if host else None),
                ["heavy_forwarder"],
                "deployment server clients",
            )
    return list(found.values())
