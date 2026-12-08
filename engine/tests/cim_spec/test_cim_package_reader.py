import io
import json
import tarfile

import pytest

from parsemaxxing import cim_spec
from parsemaxxing.cim_spec.catalog import Catalog, bundled
from parsemaxxing.cim_spec.library import (
    CimPackageRefused,
    compare,
    model_from_dict,
    model_to_dict,
    normalize_model,
    read_package,
)
from parsemaxxing.environments.versions import cim_unaccepted
from tests.cim_spec.cim_builders import APP, add, cim_tgz, model_json


def test_reads_version_and_normalizes_models():
    pkg = read_package(cim_tgz("8.5.0"))
    assert pkg.version == "8.5.0"
    assert len(pkg.sha256) == 64
    m = pkg.models["Acme_Auth"]
    root = m.datasets["Acme_Auth"]
    assert root.parent is None  # BaseEvent is not a dataset of the model
    assert root.tags == ["acmeauth"]  # the NOT (tag=x) term is not a required tag
    assert root.fields["action"].expected_values == ["success", "failure"]
    assert root.fields["dest_port"].recommended  # calculated output fields count
    assert root.fields["src"].type == "ipv4"
    failed = m.datasets["Failed_Acme_Auth"]
    assert failed.parent == "Acme_Auth"
    assert failed.constraint == 'action="failure"'
    assert failed.tags == ["acmeauth"]  # inherited
    assert "action" in failed.fields  # inherited fields
    assert m.datasets["Special_Acme_Auth"].tags == ["acmeauth", "special"]


def test_6x_and_8x_shapes_normalize_the_same():
    a = normalize_model(model_json(shape="6x"))
    b = normalize_model(model_json(shape="8x"))
    assert a == b
    assert a.sha256 == b.sha256
    assert compare(a, b) == []
    for v in ("6.3.0", "8.5.0"):
        assert read_package(cim_tgz(v, [model_json(shape="6x")])).models["Acme_Auth"] == a


def test_rest_shape_with_parent_chain_hashes_like_the_package():
    raw = model_json()
    rest = json.loads(json.dumps(raw))
    # The REST endpoint can repeat each parent's constraint in a child: same normalized model.
    root_c = rest["objects"][0]["constraints"][0]
    for obj in rest["objects"][1:]:
        obj["constraints"] = [root_c, *obj["constraints"]]
    assert normalize_model(rest).sha256 == normalize_model(raw).sha256


def test_compare_reports_every_kind_of_change():
    a = normalize_model(model_json())
    raw = model_json()
    raw["objects"][0]["fields"][0]["comment"]["expected_values"].append("pending")
    raw["objects"][0]["fields"][2]["comment"]["recommended"] = False
    raw["objects"][0]["fields"].append({"fieldName": "added_f", "type": "string"})
    raw["objects"][1]["constraints"] = [{"search": 'action="error"'}]
    raw["objects"].pop(2)
    b = normalize_model(raw)
    diff = compare(a, b)
    assert a.sha256 != b.sha256
    assert "dataset Special_Acme_Auth removed" in diff
    assert any("expected values added ['pending']" in d for d in diff)
    assert any("Acme_Auth.user: recommended changed to False" == d for d in diff)
    assert any("added_f: field added" in d for d in diff)
    assert any("Failed_Acme_Auth: constraint changed" in d for d in diff)


def test_stored_definition_round_trips_and_detects_tampering():
    m = normalize_model(model_json())
    d = json.loads(json.dumps(model_to_dict(m)))
    assert model_from_dict(d) == m
    d["datasets"]["Acme_Auth"]["fields"]["action"]["expected_values"] = ["anything"]
    with pytest.raises(CimPackageRefused, match="hash"):
        model_from_dict(d)


# --- hostile and refused packages --------------------------------------------------------------


def _with(fn):
    return cim_tgz(extra=[fn])


HOSTILE = {
    "traversal": lambda t: add(t, f"{APP}/../../etc/cron.d/x", b"x"),
    "absolute": lambda t: add(t, "/etc/passwd", b"x"),
    "dotdot model": lambda t: add(t, f"{APP}/default/data/models/../../../x.json", b"{}"),
    "symlink": lambda t: add(
        t, f"{APP}/default/data/models/l.json", type=tarfile.SYMTYPE, linkname="/etc/passwd"
    ),
    "hardlink": lambda t: add(
        t,
        f"{APP}/default/data/models/h.json",
        type=tarfile.LNKTYPE,
        linkname=f"{APP}/default/app.conf",
    ),
    "device": lambda t: add(t, f"{APP}/dev", type=tarfile.CHRTYPE),
    "fifo": lambda t: add(t, f"{APP}/fifo", type=tarfile.FIFOTYPE),
    "backslash": lambda t: add(t, f"{APP}\\..\\x", b"x"),
    "oversized member": lambda t: add(t, f"{APP}/big.bin", b"\0" * (8 * 1024 * 1024 + 1)),
}


@pytest.mark.parametrize("name", HOSTILE)
def test_hostile_packages_are_refused(name):
    with pytest.raises(CimPackageRefused):
        read_package(_with(HOSTILE[name]))


def test_too_many_members_are_refused():
    def many(t):
        for i in range(2001):
            add(t, f"{APP}/static/{i}.txt", b"")

    with pytest.raises(CimPackageRefused, match="more than 2000 members"):
        read_package(_with(many))


def test_total_size_cap_counts_unread_members():
    def bomb(t):
        for i in range(8):
            add(t, f"{APP}/static/{i}.bin", b"\0" * (8 * 1024 * 1024))

    with pytest.raises(CimPackageRefused, match="over"):
        read_package(_with(bomb))


def test_deep_json_is_refused():
    deep = model_json()
    node: dict = deep["objects"][0]
    for _ in range(70):
        node["x"] = {}
        node = node["x"]
    with pytest.raises(CimPackageRefused, match="deeper"):
        read_package(cim_tgz(models=[deep]))


def test_too_many_models_are_refused():
    models = [model_json(f"M{i}") for i in range(201)]
    with pytest.raises(CimPackageRefused, match="more than 200"):
        read_package(cim_tgz(models=models))


@pytest.mark.parametrize("version", ["6.2.9", "9.0.0", "10.1.0", "5.0.0", "8.5", "8.5.0-rc1"])
def test_versions_outside_the_table_are_refused(version):
    with pytest.raises(CimPackageRefused):
        read_package(cim_tgz(version))


@pytest.mark.parametrize("version", ["6.3.0", "8.5.0", "8.99.99"])
def test_versions_inside_the_table_are_accepted(version):
    assert read_package(cim_tgz(version)).version == version
    assert cim_unaccepted(version) is None


def test_missing_version_and_missing_models_are_refused():
    with pytest.raises(CimPackageRefused, match="no version"):
        read_package(cim_tgz(None))
    with pytest.raises(CimPackageRefused, match="no data models"):
        read_package(cim_tgz(models=[]))


def test_a_member_outside_splunk_sa_cim_is_refused():
    # splunkd would unpack another top folder as a second app on the sandbox
    with pytest.raises(CimPackageRefused, match="outside Splunk_SA_CIM"):
        read_package(_with(lambda t: add(t, "Other/default/app.conf", b"[id]\nversion=8.5.0\n")))
    with pytest.raises(CimPackageRefused, match="outside Splunk_SA_CIM"):
        read_package(_with(lambda t: add(t, "Splunk_SA_CIMx/bin/x.py", b"x")))


@pytest.mark.parametrize("bad", ["Auth|delete", "Auth Model", "../x", "", "1abc", "a" * 101])
def test_injected_model_and_dataset_names_are_refused(bad):
    m = model_json()
    m["modelName"] = bad
    with pytest.raises(CimPackageRefused):
        normalize_model(m)
    m = model_json()
    m["objects"][1]["objectName"] = bad
    with pytest.raises(CimPackageRefused):
        normalize_model(m)


def test_parent_loop_is_refused():
    m = model_json()
    m["objects"][0]["parentName"] = "Failed_Acme_Auth"
    with pytest.raises(CimPackageRefused, match="loop"):
        normalize_model(m)


def test_not_a_tar_is_refused():
    with pytest.raises(CimPackageRefused, match="readable"):
        read_package(b"not a tar at all")


def test_nothing_is_written_to_disk(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    read_package(cim_tgz())
    assert list(tmp_path.iterdir()) == []


def test_the_reader_never_opens_a_file_from_the_archive_path(monkeypatch):
    opened = []
    real = tarfile.TarFile.extract
    monkeypatch.setattr(tarfile.TarFile, "extract", lambda *a, **k: opened.append(a) or real)
    monkeypatch.setattr(tarfile.TarFile, "extractall", lambda *a, **k: opened.append(a))
    read_package(cim_tgz())
    assert opened == []


# --- catalogs -------------------------------------------------------------------------------


def test_bundled_catalog_matches_the_v1_constants():
    b = bundled()
    assert b.source == "bundled"
    for model in cim_spec.ROOT:
        assert b.root(model) == cim_spec.ROOT[model]
        assert b.children(model) == cim_spec.CHILDREN[model]
        assert set(b.tags(model)) <= set(cim_spec.TAGS[model])
    assert {t for ts in cim_spec.TAGS.values() for t in ts} <= b.allowed_tags()
    assert cim_spec.required("Authentication") == [
        "action",
        "app",
        "dest",
        "src",
        "src_user",
        "user",
    ]


def test_library_catalog_children_tags_and_hashes():
    pkg = read_package(cim_tgz())
    cat = Catalog(pkg.models, pkg.version, "library")
    assert cat.models() == ["Acme_Auth"]
    assert cat.root("Acme_Auth") == "Acme_Auth"
    assert cat.root("Acme_Auth", "Failed_Acme_Auth") == "Acme_Auth"
    # Special_ is chosen by a tag, not a field value: not a child value check.
    assert cat.children("Acme_Auth") == [("Failed_Acme_Auth", "action", "failure")]
    assert cat.required("Acme_Auth") == ["action", "dest_port", "src", "user"]
    assert cat.expected_values("Acme_Auth") == {"action": ["success", "failure"]}
    assert cat.allowed_tags() == {"acmeauth", "special"}
    assert cat.definition_hash("Acme_Auth") == pkg.models["Acme_Auth"].sha256
    assert "Acme_Auth (root dataset Acme_Auth, tags acmeauth, CIM 8.5.0)" in cat.summary(
        "Acme_Auth"
    )
    with pytest.raises(KeyError):
        cat.model("Web")


def test_multi_root_model():
    m = model_json("Acme_Endpoint")
    m["objects"].append(
        {
            "objectName": "Processes",
            "parentName": "BaseEvent",
            "constraints": [{"search": "tag=process"}],
            "fields": [],
        }
    )
    cat = Catalog({"Acme_Endpoint": normalize_model(m)}, "8.5.0", "library")
    assert cat.roots("Acme_Endpoint") == ["Acme_Endpoint", "Processes"]
    assert cat.root("Acme_Endpoint") == "Acme_Endpoint"
    assert cat.tags("Acme_Endpoint", "Processes") == ["process"]


def test_tar_reader_ignores_unwanted_members_without_reading(monkeypatch):
    data = cim_tgz(extra=[lambda t: add(t, f"{APP}/appserver/x.js", b"alert(1)")])
    seen = []
    real = tarfile.TarFile.extractfile

    def spy(self, member):
        seen.append(member.name if hasattr(member, "name") else member)
        return real(self, member)

    monkeypatch.setattr(tarfile.TarFile, "extractfile", spy)
    read_package(data)
    assert all("default/" in n for n in seen)
    assert io  # keep import for builders


def test_a_dot_segment_twin_of_a_model_is_refused():
    """P17c-M2: splunkd would install one of the two copies; the reviewer saw the other."""

    def twin(t):
        add(t, f"{APP}/default/./data/models/Acme_Auth.json", json.dumps(model_json()).encode())

    with pytest.raises(CimPackageRefused, match="unsafe member path"):
        read_package(cim_tgz(extra=[twin]))


def test_a_duplicate_unread_member_is_refused():
    def twice(t):
        add(t, f"{APP}/bin/ignored.py", b"import os\n")

    with pytest.raises(CimPackageRefused, match="duplicate"):
        read_package(cim_tgz(extra=[twice]))
