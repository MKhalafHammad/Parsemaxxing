"""Phase 17c Splunk client helpers against fakes (design 7.16): the installed CIM version, the
data model definitions over REST (unreadable means unknown, never "same"), and installing a
library package on the sandbox (only an accepted Splunk_SA_CIM package, hash checked)."""

import io
import json

import pytest
from cim_helpers import CIM_8, cim_package, hostile_package, model_json
from conftest import settings

from parsemaxxing.tools.splunk_client import SplunkClient, SplunkError

if not hasattr(SplunkClient, "install_cim"):
    pytest.skip("SplunkClient CIM helpers not built yet", allow_module_level=True)
library = pytest.importorskip("parsemaxxing.cim_spec.library")


class Resp:
    def __init__(self, body: bytes):
        self.body = io.BytesIO(body)


class FakeService:
    def __init__(self, replies: dict | None = None):
        self.replies = replies or {}
        self.posts: list[tuple] = []
        self.gets: list[tuple] = []

    def get(self, path, **kw):
        self.gets.append((path, kw))
        reply = self.replies[path]
        if isinstance(reply, Exception):
            raise reply
        return Resp(reply)

    def post(self, path, **kw):
        self.posts.append((path, kw))


def client(tmp_path, search=None):
    tmp_path.chmod(0o700)
    return SplunkClient(settings(tmp_path), search=search or FakeService(), deploy=FakeService())


def entry(content: dict, name: str = "Splunk_SA_CIM") -> bytes:
    return json.dumps({"entry": [{"name": name, "content": content}]}).encode()


@pytest.mark.parametrize(
    "content,expected",
    [
        ({"version": "8.7.0"}, "8.7.0"),
        ({"version": "6.3.0"}, "6.3.0"),
        ({"version": "8.7.0; rm -rf /"}, None),
        ({"version": "<script>"}, None),
        ({}, None),
    ],
)
def test_installed_cim_version_reads_only_a_clean_version(tmp_path, content, expected):
    c = client(tmp_path, FakeService({"apps/local/Splunk_SA_CIM": entry(content)}))
    assert c.installed_cim_version() == expected


def test_datamodels_reads_definitions_and_marks_unreadable_ones_unknown(tmp_path):
    good = json.dumps(model_json("Web"))
    body = json.dumps(
        {
            "entry": [
                {"name": "Web", "content": {"description": good}},
                {"name": "Broken", "content": {"description": "{not json"}},
                {"name": "Deep", "content": {"description": "[" * 80 + "]" * 80}},
                {"name": "../../etc", "content": {"description": good}},
                {"name": "Empty", "content": {}},
            ]
        }
    ).encode()
    c = client(tmp_path, FakeService({"datamodel/model": body}))
    got = c.datamodels()
    assert library.normalize_model(got["Web"]).name == "Web"
    assert got["Broken"] is None and got["Deep"] is None and got["Empty"] is None
    assert "../../etc" not in got
    _path, kw = c.search.gets[0]
    assert kw.get("count") == 0


def _write(tmp_path, data: bytes, name: str = "cim.tgz"):
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_install_cim_installs_an_accepted_package(tmp_path):
    data = cim_package(CIM_8)
    c = client(tmp_path)
    path = _write(tmp_path, data)
    assert c.install_cim(path, library.read_package(data).sha256) == CIM_8
    assert c.deploy.posts[0][0] == "apps/local"
    assert c.search.posts == []  # the deploy token installs; the read account never writes


def test_install_cim_refuses_a_changed_package(tmp_path):
    c = client(tmp_path)
    path = _write(tmp_path, cim_package(CIM_8))
    with pytest.raises(SplunkError):
        c.install_cim(path, "0" * 64)
    assert c.deploy.posts == []


def test_install_cim_refuses_a_package_outside_the_packages_folder(tmp_path):
    c = client(tmp_path)
    elsewhere = tmp_path / "sub"
    elsewhere.mkdir()
    with pytest.raises(ValueError):
        c.install_cim(_write(elsewhere, cim_package(CIM_8)))
    assert c.deploy.posts == []


@pytest.mark.parametrize("kind", ["symlink", "traversal", "version_9", "wrong_app"])
def test_install_cim_refuses_hostile_packages_without_posting(tmp_path, kind):
    """wrong_app: an app named `search` passes as a CIM package today and would replace the
    sandbox's search app with update=true."""
    c = client(tmp_path)
    with pytest.raises(library.CimPackageRefused):
        c.install_cim(_write(tmp_path, hostile_package(kind)))
    assert c.deploy.posts == []
