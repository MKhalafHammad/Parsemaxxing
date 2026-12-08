"""CIM library acceptance (design 7.16, Phase 17c), qa suite: read every model of 6.3.0 and
8.x packages, refuse hostile packages and versions outside the table, detect a modified model
as a diff. Every package is synthetic and built in memory (cim_helpers); nothing is ever
extracted or run."""

import copy
import hashlib
import json
import tarfile

import pytest
from cim_helpers import (
    APP,
    CIM_6,
    CIM_8,
    HOSTILE,
    MODELS,
    MODELS_8_EXTRA,
    NT_8_FIELD,
    _info,
    cim_package,
    definitions,
    hostile_package,
    model_json,
    package_members,
    tgz,
)

library = pytest.importorskip("parsemaxxing.cim_spec.library")
catalog_mod = pytest.importorskip("parsemaxxing.cim_spec.catalog")
from parsemaxxing.environments import versions  # noqa: E402

CimPackageRefused = library.CimPackageRefused


@pytest.fixture(scope="module")
def pkg6():
    return library.read_package(cim_package(CIM_6))


@pytest.fixture(scope="module")
def pkg8():
    return library.read_package(cim_package(CIM_8))


# --- acceptance: every model of 6.3.0 and the newest 8.x is read ------------------------------


@pytest.mark.parametrize("version", [CIM_6, CIM_8])
def test_every_model_and_dataset_is_read(version):
    data = cim_package(version)
    pkg = library.read_package(data)
    defs = definitions(version)
    assert pkg.version == version
    assert pkg.sha256 == hashlib.sha256(data).hexdigest()
    assert set(pkg.models) == set(defs)
    for name, datasets in defs.items():
        model = pkg.models[name]
        assert model.name == name
        assert set(model.datasets) == set(datasets), name
        assert len(model.sha256) == 64
        for ds, (parent, _, fields, calcs) in datasets.items():
            got = model.datasets[ds]
            assert got.parent == parent, (name, ds)
            for fname, spec in {**fields, **calcs}.items():
                field = got.fields[fname]
                assert field.recommended is spec["recommended"], (name, ds, fname)
                assert field.type == spec["type"], (name, ds, fname)
                assert field.expected_values == spec["expected_values"], (name, ds, fname)
                assert field.description, (name, ds, fname)


def test_children_inherit_fields_and_tags(pkg8):
    auth = pkg8.models["Authentication"].datasets
    assert set(auth["Authentication"].tags) == {"authentication"}
    assert set(auth["Failed_Authentication"].tags) == {"authentication"}
    assert set(auth["Default_Authentication"].tags) == {"authentication", "default"}
    assert set(auth["Failed_Default_Authentication"].tags) == {"authentication", "default"}
    assert "user" in auth["Failed_Default_Authentication"].fields  # inherited from the root
    nt = pkg8.models["Network_Traffic"].datasets
    assert set(nt["Blocked_Traffic"].tags) == {"network", "communicate"}
    assert set(pkg8.models["Network_Resolution"].datasets["DNS"].tags) == {
        "network",
        "resolution",
        "dns",
    }


def test_a_not_group_never_adds_a_required_tag():
    """`NOT (action=success user=*$)` and `NOT tag=x` exclude; they are never tags to set."""
    assert library.tags_of('tag=a NOT tag=b NOT (tag=c OR x=1) tag="d"') == ["a", "d"]


def test_calculated_fields_are_read(pkg8):
    web = pkg8.models["Web"].datasets["Web"].fields
    assert web["url_domain"].recommended is True


def test_6x_and_8x_shapes_normalize_the_same():
    """The normalizer gives the same result for the 6.x and 8.x JSON layouts (D10)."""
    for name in MODELS:
        if name == "Network_Traffic":
            continue  # 8.x adds a field there on purpose
        a = library.normalize_model(model_json(name, "6x", MODELS))
        b = library.normalize_model(model_json(name, "8x", MODELS))
        assert a.sha256 == b.sha256, name
        assert library.compare(a, b) == [], name


def test_package_and_rest_shapes_hash_the_same(pkg8):
    """The REST `datamodel/model` entry carries the same JSON as text; one canonical hash."""
    for name in pkg8.models:
        rest = {"description": json.dumps(model_json(name, "8x", definitions(CIM_8)))}
        assert library.normalize_model(json.loads(rest["description"])).sha256 == (
            pkg8.models[name].sha256
        )


def test_hash_ignores_key_order_and_whitespace():
    raw = model_json("Authentication")
    shuffled = json.loads(json.dumps(raw, indent=4, sort_keys=True))
    assert library.normalize_model(raw).sha256 == library.normalize_model(shuffled).sha256


# --- modified models: a readable diff ---------------------------------------------------------


def _modified(name: str, change) -> tuple:
    raw = model_json(name)
    mod = copy.deepcopy(raw)
    change(mod)
    return library.normalize_model(raw), library.normalize_model(mod)


def _root_field(raw: dict, field: str) -> dict:
    return next(f for f in raw["objects"][0]["fields"] if f["fieldName"] == field)


@pytest.mark.parametrize(
    "change,expect",
    [
        (lambda m: _root_field(m, "action")["comment"]["expected_values"].append("blocked"),
         ["action", "blocked"]),
        (lambda m: _root_field(m, "src_user")["comment"].update(recommended=False),
         ["src_user", "recommended"]),
        (lambda m: m["objects"][0]["fields"].append(
            {"fieldName": "acme_risk", "type": "number", "comment": {"recommended": True}}),
         ["acme_risk", "added"]),
        (lambda m: m["objects"][0]["fields"].remove(_root_field(m, "app")), ["app", "removed"]),
        (lambda m: m["objects"][0]["constraints"][0].update(search="tag=authentication"),
         ["constraint"]),
        (lambda m: _root_field(m, "duration").update(type="string"), ["duration", "type"]),
        (lambda m: m["objects"].append(
            {"objectName": "Acme_Logons", "parentName": "Authentication",
             "constraints": [{"search": 'app="acme"'}], "fields": []}),
         ["Acme_Logons", "added"]),
        (lambda m: m["objects"].pop(), ["Failed_Default_Authentication", "removed"]),
    ],
    ids=["value", "flag", "field_added", "field_removed", "constraint", "type", "ds_added",
         "ds_removed"],
)  # fmt: skip
def test_a_modified_model_is_detected_as_a_diff(change, expect):
    original, modified = _modified("Authentication", change)
    assert original.sha256 != modified.sha256
    diff = library.compare(original, modified)
    assert diff, "a modified model must show a difference"
    assert any(all(word in line for word in expect) for line in diff), diff


def test_compare_between_versions_names_the_exact_difference(pkg6, pkg8):
    ds, field = NT_8_FIELD
    diff = library.compare(pkg6.models["Network_Traffic"], pkg8.models["Network_Traffic"])
    # the root gains the field and every child inherits it; nothing else differs
    assert f"{ds}.{field}: field added" in diff
    assert all(f".{field}: field added" in line for line in diff), diff
    assert set(pkg8.models) - set(pkg6.models) == set(MODELS_8_EXTRA)


def test_compare_is_directional(pkg6, pkg8):
    a, b = pkg6.models["Network_Traffic"], pkg8.models["Network_Traffic"]
    assert "added" in library.compare(a, b)[0]
    assert "removed" in library.compare(b, a)[0]


def test_stored_model_round_trip_checks_its_hash(pkg8):
    model = pkg8.models["Web"]
    stored = library.model_to_dict(model)
    assert library.model_from_dict(json.loads(json.dumps(stored))).sha256 == model.sha256
    stored["datasets"]["Web"]["fields"]["action"]["recommended"] = False
    with pytest.raises(CimPackageRefused):
        library.model_from_dict(stored)


# --- catalog over a library package -----------------------------------------------------------


def test_catalog_over_a_library_package(pkg8):
    cat = catalog_mod.Catalog(pkg8.models, pkg8.version, "library")
    assert cat.models() == sorted(definitions(CIM_8))
    assert cat.root("Network_Traffic") == "All_Traffic"
    assert cat.root("Network_Traffic", "Blocked_Traffic") == "All_Traffic"
    assert set(cat.tags("Web")) == {"web"}
    assert cat.required("Authentication") == ["action", "app", "dest", "src", "src_user", "user"]
    assert cat.expected_values("Authentication")["action"] == [
        "success",
        "failure",
        "pending",
        "error",
    ]
    assert ("Blocked_Traffic", "action", "blocked") in cat.children("Network_Traffic")
    assert ("Failed_Authentication", "action", "failure") in cat.children("Authentication")
    assert cat.definition_hash("Web") == pkg8.models["Web"].sha256
    assert "Endpoint" in cat.models() and len(cat.roots("Endpoint")) == 3
    assert {"dns", "resolution", "malware", "ids", "change"} <= cat.allowed_tags()
    summary = cat.summary("Network_Resolution")
    assert "reply_code (required)" in summary and "NXDomain" in summary
    with pytest.raises(KeyError):
        cat.model("Not_A_Model")


def test_bundled_catalog_keeps_v1_answers():
    """cim_spec.json stays the test fixture and fallback; v1 module functions still work."""
    from parsemaxxing import cim_spec

    cat = catalog_mod.bundled()
    assert cat.source == "bundled"
    for model in ("Authentication", "Network_Traffic", "Web"):
        assert cat.required(model) == cim_spec.required(model)
        assert cat.expected_values(model) == cim_spec.expected_values(model)
        # the catalog gives the root constraint's tags; v1 TAGS also set Web's child tag proxy
        assert set(cat.tags(model)) <= set(cim_spec.TAGS[model])
        assert sorted(cat.children(model)) == sorted(cim_spec.CHILDREN[model])


# --- versions outside the table ----------------------------------------------------------------


@pytest.mark.parametrize("version", ["6.3.0", "6.10.2", "7.0.0", "8.5.0", "8.99.99"])
def test_versions_inside_the_table_are_accepted(version):
    assert versions.cim_unaccepted(version) is None
    assert library.read_package(cim_package(version)).version == version


@pytest.mark.parametrize(
    "version", ["6.2.0", "6.2.99", "5.3.1", "9.0.0", "10.0.0", "6.3", "8.x", "", "6.3.0-beta"]
)
def test_versions_outside_the_table_are_refused_with_the_reason(version):
    assert versions.cim_unaccepted(version)
    with pytest.raises(CimPackageRefused) as e:
        library.read_package(cim_package(CIM_8, app_version=version))
    assert str(e.value)


# --- hostile packages ---------------------------------------------------------------------------


@pytest.fixture
def no_extraction(monkeypatch):
    """Reading a package never extracts anything: extract and extractall fail loudly."""

    def boom(*a, **k):
        raise AssertionError("a CIM package was extracted")

    monkeypatch.setattr(tarfile.TarFile, "extract", boom)
    monkeypatch.setattr(tarfile.TarFile, "extractall", boom)


@pytest.mark.parametrize("kind", HOSTILE)
def test_hostile_packages_are_refused(kind, no_extraction, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(CimPackageRefused) as e:
        library.read_package(hostile_package(kind))
    assert str(e.value)
    assert len(str(e.value)) < 600  # the reason is short, never the member's content
    assert list(tmp_path.iterdir()) == []  # nothing written


def test_a_normal_package_is_read_without_extraction(no_extraction, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert library.read_package(cim_package(CIM_8)).models
    assert list(tmp_path.iterdir()) == []


def test_package_scripts_are_never_run_or_read(monkeypatch):
    """The package's bin/ script would raise SystemExit if it ever ran; only app.conf and the
    model JSON are read."""
    seen = []
    real = library.read_members

    def spy(data, want, *a, **k):
        out = real(data, want, *a, **k)
        seen.extend(out)
        return out

    monkeypatch.setattr(library, "read_members", spy)
    library.read_package(cim_package(CIM_8))
    assert seen and all(
        n == f"{APP}/default/app.conf" or n.startswith(f"{APP}/default/data/models/") for n in seen
    )


def test_a_model_under_another_app_is_refused():
    body = json.dumps(model_json("Web")).encode()
    extra = [(_info("Other_App/default/data/models/Web2.json", body), body)]
    with pytest.raises(CimPackageRefused):
        library.read_package(tgz(package_members(CIM_8) + extra))


def test_a_model_defined_twice_is_refused():
    body = json.dumps(model_json("Web")).encode()
    extra = [(_info(f"{APP}/default/data/models/WebCopy.json", body), body)]
    with pytest.raises(CimPackageRefused):
        library.read_package(tgz(package_members(CIM_8) + extra))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda m: m.update(modelName="../../etc"),
        lambda m: m["objects"][0].update(objectName="Web; | delete"),
        lambda m: m["objects"][0]["fields"][0].update(fieldName="a b|c"),
        lambda m: m.update(objects="not a list"),
        lambda m: m.update(objects=[]),
        lambda m: [o.update(parentName=o["objectName"]) for o in m["objects"]],
    ],
    ids=["model_name", "dataset_name", "field_name", "objects_type", "no_objects", "self_parent"],
)
def test_hostile_model_json_is_refused_or_contained(mutate):
    raw = model_json("Web")
    mutate(raw)
    try:
        model = library.normalize_model(raw)
    except CimPackageRefused:
        return
    # a self-parent is contained: every dataset becomes a root, nothing loops
    assert all(ds.parent is None for ds in model.datasets.values())


def test_parent_loop_is_refused():
    raw = model_json("Web")
    raw["objects"][1]["parentName"] = "Storage"
    raw["objects"][2]["parentName"] = "Proxy"
    raw["objects"][0]["parentName"] = "Proxy"
    with pytest.raises(CimPackageRefused):
        library.normalize_model(raw)


def test_no_cim_package_is_committed():
    """The repo never holds a Splunk_SA_CIM package or a data model JSON (design 7.16)."""
    import subprocess

    from parsemaxxing.config import REPO

    files = subprocess.run(
        ["git", "ls-files"],  # noqa: S607
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    hits = [
        f
        for f in files
        if "splunk_sa_cim" in f.lower() and f.endswith((".tgz", ".tar.gz", ".spl", ".tar"))
    ]
    hits += [f for f in files if "/default/data/models/" in f and f.endswith(".json")]
    assert hits == []
