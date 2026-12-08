"""Read selected members of an uploaded tar archive in memory (design 7.16, 7.12 spec bundles).

Nothing is extracted to disk and nothing from the archive is ever run. The whole archive is
refused on: a link, device or FIFO; an absolute path, a `..` part, a backslash or NUL in a
name, a `.` or empty part; too many members; a member over the size cap; too much in total
(counted over every member, read or not, so a compressed bomb is bounded); any file name twice
(splunkd would install one copy nobody reviewed). Directories and members the caller does not
want are skipped without being read. The archive is decompressed through a counting reader:
headers (pax, GNU long names) may use only a small allowance beyond the members' own data, so
a header bomb is refused before tarfile buffers it.
"""

import bz2
import gzip
import io
import lzma
import tarfile
import zlib
from collections.abc import Callable

MAX_ARCHIVE = 64 * 1024 * 1024
MAX_MEMBERS = 2000
MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 64 * 1024 * 1024
HEADER_ALLOWANCE = 64 * 1024  # per member: header blocks, pax records, long names, read-ahead


class ArchiveRefused(ValueError):
    """The archive breaks the safe-tar rules; the message names the reason."""


def member_name(name: str) -> str:
    """The member's path with one leading './' removed; refused if it could escape."""
    if "\\" in name or "\x00" in name or name.startswith("/"):
        raise ArchiveRefused(f"unsafe member path {name[:200]!r}")
    name = name.removeprefix("./")
    if name == ".":  # the archive's own root folder (`tar -C dir .`)
        return name
    if any(part in ("..", ".", "") for part in name.removesuffix("/").split("/")):
        raise ArchiveRefused(f"unsafe member path {name[:200]!r}")
    return name


class _Budget(io.RawIOBase):
    """The decompressed stream; reading past `budget` bytes refuses the archive."""

    def __init__(self, raw):
        self.raw, self.used, self.budget = raw, 0, HEADER_ALLOWANCE

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        size = self.budget - self.used + 1 if size < 0 else size
        chunk = self.raw.read(min(size, self.budget - self.used + 1))
        self.used += len(chunk)
        if self.used > self.budget:
            raise ArchiveRefused("archive headers are over the size allowance")
        return chunk


def _decompressed(data: bytes):
    if data.startswith(b"\x1f\x8b"):
        return gzip.GzipFile(fileobj=io.BytesIO(data))
    if data.startswith(b"BZh"):
        return bz2.BZ2File(io.BytesIO(data))
    if data.startswith(b"\xfd7zXZ\x00"):
        return lzma.LZMAFile(io.BytesIO(data))
    return io.BytesIO(data)


def read_members(
    data: bytes,
    want: Callable[[str], bool],
    max_members: int = MAX_MEMBERS,
    max_file: int = MAX_FILE,
    max_total: int = MAX_TOTAL,
    root: str | None = None,
) -> dict[str, bytes]:
    """{member path: bytes} for every regular file `want` accepts. root: every member must be
    that top folder or inside it (an app package that installs exactly one app)."""
    if len(data) > MAX_ARCHIVE:
        raise ArchiveRefused(f"archive larger than {MAX_ARCHIVE} bytes")
    out: dict[str, bytes] = {}
    seen: set[str] = set()
    total = 0
    stream = _Budget(_decompressed(data))
    try:
        # Stream mode: tarfile reads the counted stream forward only, never the whole archive.
        with tarfile.open(fileobj=stream, mode="r|") as tar:
            for n, member in enumerate(tar):
                if n >= max_members:
                    raise ArchiveRefused(f"more than {max_members} members")
                # This member's data (read or skipped) and the next header; unused allowance
                # never carries over (P17c-L9).
                stream.budget = stream.used + -(-member.size // 512) * 512 + HEADER_ALLOWANCE
                name = member_name(member.name)
                if (
                    root is not None
                    and name.rstrip("/") != root
                    and not name.startswith(root + "/")
                ):
                    raise ArchiveRefused(f"member {name[:200]!r} is outside {root}/")
                if member.issym() or member.islnk():
                    raise ArchiveRefused(f"link member {name[:200]!r}")
                if member.isdir():
                    continue
                if name in seen:
                    raise ArchiveRefused(f"duplicate member {name[:200]!r}")
                seen.add(name)
                if not member.isfile():
                    raise ArchiveRefused(f"special member {name[:200]!r}")
                if member.size > max_file:
                    raise ArchiveRefused(f"member {name[:200]!r} is over {max_file} bytes")
                total += member.size
                if total > max_total:
                    raise ArchiveRefused(f"archive content over {max_total} bytes")
                if not want(name):
                    continue
                body = tar.extractfile(member)
                out[name] = body.read(max_file + 1) if body else b""
    except (tarfile.TarError, EOFError, OSError, ValueError, lzma.LZMAError, zlib.error) as e:
        if isinstance(e, ArchiveRefused):
            raise
        raise ArchiveRefused("not a readable tar archive") from None
    return out
