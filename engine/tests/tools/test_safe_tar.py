"""Safe-tar reader (appsec P17c-M1, P17c-M2): header bombs, dot segments and duplicates."""

import bz2
import io
import lzma
import tarfile
import tracemalloc

import pytest

from parsemaxxing.tools.safe_tar import ArchiveRefused, read_members

BOMB = 50 * 1024 * 1024


def _tar(members, fmt=tarfile.PAX_FORMAT, mode="w:gz") -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode, format=fmt) as t:
        for info, data in members:
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _info(name, **pax):
    i = tarfile.TarInfo(name)
    i.pax_headers = pax
    return i


def _refused_peak(data: bytes) -> int:
    """Peak bytes Python allocated while the reader refused the archive."""
    tracemalloc.start()
    try:
        with pytest.raises(ArchiveRefused, match="header"):
            read_members(data, lambda n: True)
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_a_pax_header_bomb_is_refused_before_it_is_buffered():
    data = _tar([(_info("app/a.conf", comment="A" * BOMB), b"x")])
    assert len(data) < 200_000  # a tiny upload that would expand to 50 MiB of header
    assert _refused_peak(data) < 4 * 1024 * 1024  # the 50 MiB header was never held


def test_a_gnu_long_name_bomb_is_refused_before_it_is_buffered():
    data = _tar([(_info("app/" + "a" * BOMB), b"x")], fmt=tarfile.GNU_FORMAT)
    assert _refused_peak(data) < 4 * 1024 * 1024


def test_normal_pax_and_long_names_still_read():
    long = "app/" + "d" * 300 + "/x.conf"
    data = _tar([(_info(long, comment="ok"), b"a=1\n"), (_info("app/y.conf"), b"b")])
    assert read_members(data, lambda n: True) == {long: b"a=1\n", "app/y.conf": b"b"}


@pytest.mark.parametrize("mode", ["w", "w:bz2", "w:xz"])
def test_plain_bz2_and_xz_archives_still_read(mode):
    data = _tar([(_info("app/x.conf"), b"k=v\n")], mode=mode)
    assert read_members(data, lambda n: True) == {"app/x.conf": b"k=v\n"}


@pytest.mark.parametrize(
    "compress", [bz2.compress, lzma.compress, lambda b: b], ids=["bz2", "xz", "plain"]
)
def test_header_bombs_are_refused_in_every_compression(compress):
    raw = _tar([(_info("app/a", comment="A" * (8 * 1024 * 1024)), b"x")], mode="w")
    with pytest.raises(ArchiveRefused, match="header"):
        read_members(compress(raw), lambda n: True)


@pytest.mark.parametrize(
    "name",
    [
        "app/default/./data/models/Web.json",
        "app//default/app.conf",
        "app/default/.",
        "app/./x",
        "./app/./x",
    ],
)
def test_dot_and_empty_segments_are_refused(name):
    with pytest.raises(ArchiveRefused, match="unsafe member path"):
        read_members(_tar([(_info(name), b"x")]), lambda n: True)


def test_the_archive_root_folder_and_one_leading_dot_slash_are_fine():
    root = tarfile.TarInfo(".")
    root.type = tarfile.DIRTYPE
    data = _tar([(root, b""), (_info("./app/x"), b"1")])
    assert read_members(data, lambda n: True) == {"app/x": b"1"}


def test_a_duplicate_is_refused_even_when_the_caller_does_not_read_it():
    data = _tar([(_info("app/bin/x.py"), b"1"), (_info("./app/bin/x.py"), b"2")])
    with pytest.raises(ArchiveRefused, match="duplicate"):
        read_members(data, lambda n: n.endswith(".conf"))


def test_unused_header_allowance_does_not_add_up():
    """P17c-L9: many small members once saved up their allowance for one huge pax header."""
    dirs = []
    for i in range(1998):
        d = tarfile.TarInfo(f"app/d{i}")
        d.type = tarfile.DIRTYPE
        dirs.append((d, b""))
    data = _tar([*dirs, (_info("app/x.conf", comment="A" * (16 * 1024 * 1024)), b"x")])
    assert _refused_peak(data) < 4 * 1024 * 1024
