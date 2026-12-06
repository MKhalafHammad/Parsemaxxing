import pytest

from parsemaxxing.environments.topology import DiscoveryError, discover, map_roles
from tests.environments.fakes import FakeTransport, entry

URL = "https://sh1.example.com:8089"
AUTH = {"authentication/current-context": (200, [entry({"username": "r", "capabilities": []})])}


def test_standalone():
    t = FakeTransport(
        {
            **AUTH,
            "server/roles": (
                200,
                [entry({"role_list": ["indexer", "search_head", "kv_store", "license_manager"]})],
            ),
        }
    )
    nodes = discover(URL, "tok", transport=t)
    assert [(n.host, n.roles, n.source) for n in nodes] == [
        ("sh1.example.com", ["standalone"], "this node")
    ]


def test_shc_and_indexer_cluster():
    t = FakeTransport(
        {
            **AUTH,
            "server/roles": (
                200,
                [entry({"role_list": ["search_head", "shc_member", "cluster_search_head"]})],
            ),
            "shcluster/member/members": (
                200,
                [
                    entry({"mgmt_uri": "https://sh1.example.com:8089"}),
                    entry({"mgmt_uri": "https://sh2.example.com:8089"}),
                ],
            ),
            "shcluster/config": (
                200,
                [entry({"conf_deploy_fetch_url": "https://deployer.example.com:8089"})],
            ),
            "cluster/config": (200, [entry({"manager_uri": "https://cm.example.com:8089"})]),
            "search/distributed/peers": (
                200,
                [
                    entry(
                        {"server_roles": ["indexer", "cluster_peer"]}, name="idx1.example.com:8089"
                    ),
                ],
            ),
            "deployment/server/clients": (
                200,
                [
                    entry({"hostname": "hf1.example.com", "package": "enterprise"}),
                    entry({"hostname": "uf1.example.com", "package": "universal_forwarder"}),
                    entry({"hostname": "unknown.example.com"}),
                ],
            ),
        }
    )
    nodes = {n.host: n for n in discover(URL, "tok", transport=t)}
    assert nodes["sh1.example.com"].roles == ["search_head", "shc_member"]
    assert nodes["sh1.example.com"].source == "this node, SHC member list"
    assert nodes["sh2.example.com"].source == "SHC member list"
    assert nodes["deployer.example.com"].roles == ["shc_deployer"]
    assert nodes["cm.example.com"].roles == ["cluster_manager"]
    assert nodes["idx1.example.com"].roles == ["indexer"]
    assert nodes["hf1.example.com"].roles == ["heavy_forwarder"]
    assert "uf1.example.com" not in nodes and "unknown.example.com" not in nodes


def test_hostile_reported_urls_are_dropped():
    t = FakeTransport(
        {
            **AUTH,
            "shcluster/member/members": (
                200,
                [
                    entry({"mgmt_uri": "http://sh2.example.com:8089"}),
                    entry({"mgmt_uri": "https://169.254.169.254"}),
                    entry({"mgmt_uri": "https://user:pw@sh3.example.com:8089"}),
                    entry({"mgmt_uri": "https://2130706433:8089"}),
                ],
            ),
        }
    )
    assert [n.host for n in discover(URL, "tok", transport=t)] == ["sh1.example.com"]


def test_entry_node_failures():
    with pytest.raises(DiscoveryError, match="refused"):
        discover(URL, "tok", transport=FakeTransport({"authentication/current-context": (401, {})}))
    with pytest.raises(DiscoveryError, match="https"):
        discover("http://sh1.example.com", "tok", transport=FakeTransport(AUTH))
    with pytest.raises(DiscoveryError, match="redirect"):
        discover(URL, "tok", transport=FakeTransport({"authentication/current-context": (301, {})}))


def test_map_roles():
    assert map_roles(["cluster_master"]) == ["cluster_manager"]
    assert map_roles(["heavyweight_forwarder", "deployment_server"]) == [
        "deployment_server",
        "heavy_forwarder",
    ]
    assert map_roles(["indexer", "search_head", "shc_member"]) == [
        "indexer",
        "search_head",
        "shc_member",
    ]
    assert map_roles([1, None, "bogus"]) == []
