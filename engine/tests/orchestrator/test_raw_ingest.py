"""Non-UTF-8 samples reach Splunk as uploaded (design 7.17): the run ingests the kept bytes
unchanged, a UTF-8 sample still goes as text, and a masked regression set is encoded back into
the sample's own encoding (BOM as the original had it) so the version's CHARSET reads it."""

import shutil

import pytest
from conftest import FIXTURES, PROFILE, FakeSplunk, fake_llm, proposal, vpn_events

from parsemaxxing.agents.profiler import LogProfile
from parsemaxxing.orchestrator.caps import IngestCaps
from parsemaxxing.orchestrator.run import Run, encode_like, ingest_body, run


class BodySplunk(FakeSplunk):
    def __init__(self, per_attempt):
        super().__init__(per_attempt)
        self.bodies: list[str | bytes] = []

    def ingest(self, index, sourcetype, body, source):
        self.bodies.append(body)
        text = body.decode("utf-16") if isinstance(body, bytes) else body
        super().ingest(index, sourcetype, text, source)


def sample(tmp_path, encode) -> tuple:
    work = tmp_path / "in"
    work.mkdir()
    shutil.copy(FIXTURES / "acme_vpn.manifest.json", work / "acme_vpn.manifest.json")
    raw = encode((FIXTURES / "acme_vpn.json").read_text(encoding="utf-8"))
    (work / "acme_vpn.json").write_bytes(raw)
    return work / "acme_vpn.json", raw


@pytest.fixture
def pkgs(tmp_path):
    d = tmp_path / "packages"
    d.mkdir(mode=0o755)
    return d


def test_a_utf16_sample_is_ingested_as_its_bytes(tmp_path, pkgs, manifest):
    path, raw = sample(tmp_path, lambda t: b"\xff\xfe" + t.encode("utf-16-le"))
    splunk = BodySplunk([vpn_events(manifest)])
    llm = fake_llm(tmp_path, [PROFILE | {"encoding": "utf-16le"}, proposal()])
    run(path, llm, splunk, "pmx_test", pkgs, out=lambda *_: None, stages=("index-time",))
    assert splunk.bodies == [raw]  # never re-encoded


def test_a_utf8_sample_is_still_sent_as_text(tmp_path, pkgs, manifest):
    path, raw = sample(tmp_path, lambda t: t.encode("utf-8"))
    splunk = BodySplunk([vpn_events(manifest)])
    run(
        path,
        fake_llm(tmp_path, [PROFILE, proposal()]),
        splunk,
        "pmx_test",
        pkgs,
        out=lambda *_: None,
        stages=("index-time",),
    )
    assert splunk.bodies == [raw.decode("utf-8")]


def test_encode_like():
    assert encode_like("é\n", "UTF-16LE", bom=True) == b"\xff\xfe" + "é\n".encode("utf-16-le")
    assert encode_like("é\n", "utf-16be") == "é\n".encode("utf-16-be")
    assert encode_like("é\n", "latin-1") == b"\xe9\n"
    assert encode_like("é\n", "utf-8") == "é\n"
    assert encode_like("é\n", "x-unknown") == "é\n"
    with pytest.raises(UnicodeEncodeError):
        encode_like("中", "latin-1")
    assert ingest_body("ab", b"\xff\xfe" + "ab".encode("utf-16-le")) == b"\xff\xfea\x00b\x00"
    assert ingest_body("a", b"a") == "a"


def test_a_masked_set_is_encoded_back_into_the_samples_encoding(tmp_path, pkgs):
    path, _ = sample(tmp_path, lambda t: b"\xff\xfe" + t.encode("utf-16-le"))
    splunk = BodySplunk([])
    r = Run(
        path,
        fake_llm(tmp_path, []),
        splunk,
        "pmx_test",
        pkgs,
        lambda *_: None,
        3,
        IngestCaps(None, job_mb=20, daily_mb=500),
    )
    r.prof = LogProfile.model_validate(PROFILE | {"encoding": "utf-16le"})
    r.st, r.app = "acme:vpn__test_x_a1", "TA-parsemaxxing-acme-vpn__test_x"
    r.masked_regression(r.prof)  # the checks after the ingest fail on the fake: not kept
    (body,) = splunk.bodies
    assert isinstance(body, bytes) and body.startswith(b"\xff\xfe")
    masked = body[2:].decode("utf-16-le")
    assert masked.count("\n") == len([ln for ln in r.text.splitlines() if ln.strip()])
    assert masked != r.text
