"""Read a stored package's files in memory (design 7.15 "View any version").

The tar is never extracted to disk. Every member must be a regular file of this app on the
package allowlist; links, devices, directories, paths outside the app and duplicates are refused,
and member count, file size and total size are capped. A file is looked up only by exact
equality with a listed path: nothing is joined or normalised.
"""

import hashlib
import io
import tarfile

from parsemaxxing.ta_builder import package

MAX_MEMBERS = 64
MAX_FILE = 1024 * 1024
MAX_TOTAL = 8 * 1024 * 1024


class PackageRefused(ValueError):
    """The package or the requested path breaks the package rules."""


def package_bytes(data: bytes, app: str) -> dict[str, bytes]:
    """{path inside the app: bytes} for every member, under the rules above."""
    if not app or "/" in app or app in {".", ".."}:
        raise PackageRefused("invalid app name")
    files: dict[str, bytes] = {}
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tar:
            for n, member in enumerate(tar):
                if n >= MAX_MEMBERS:
                    raise PackageRefused(f"{app}'s package has more than {MAX_MEMBERS} members")
                top, _, rel = member.name.partition("/")
                if not member.isfile() or top != app or not package.ALLOWED_FILES.fullmatch(rel):
                    raise PackageRefused(f"unexpected member {member.name!r} in {app}'s package")
                if rel in files:
                    raise PackageRefused(f"duplicate member {member.name!r} in {app}'s package")
                if member.size > MAX_FILE or total + member.size > MAX_TOTAL:
                    raise PackageRefused(f"member {member.name!r} is over the size cap")
                total += member.size
                files[rel] = tar.extractfile(member).read(MAX_FILE + 1)
    except (tarfile.TarError, EOFError, OSError) as e:
        raise PackageRefused(f"{app}'s package is not a readable archive") from e
    return files


def package_files(data: bytes, app: str) -> dict[str, str]:
    """A kept package's files as UTF-8 text (the v1 `promote.package_files` contract)."""
    try:
        return {rel: raw.decode("utf-8") for rel, raw in package_bytes(data, app).items()}
    except UnicodeDecodeError as e:
        raise PackageRefused(f"{app}'s package has a file that is not UTF-8") from e


def file_list(data: bytes, app: str) -> list[dict]:
    return [
        {"path": rel, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        for rel, raw in sorted(package_bytes(data, app).items())
    ]


def read_file(data: bytes, app: str, path: str) -> bytes:
    files = package_bytes(data, app)
    if not isinstance(path, str) or path not in files:
        raise PackageRefused("no such file in this version")
    return files[path]
