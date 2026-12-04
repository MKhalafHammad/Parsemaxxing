"""Content-addressed, write-once package store (design 7.15).

`root/<sha256>.tgz`, flat. A key is always the SHA-256 of the bytes, never a caller path. A key is
written once (temp file, fsync, re-read and verify, hard link into place, read-only) and never
overwritten or removed: this class has no delete or overwrite method on purpose. Every read
verifies the hash.
"""

import hashlib
import os
import re
import stat
import uuid
from collections.abc import Iterator
from pathlib import Path

KEY = re.compile(r"[0-9a-f]{64}")
MAX_PACKAGE = 50 * 1024 * 1024


class IntegrityError(Exception):
    """The stored bytes do not have the hash of their key."""

    def __init__(self, key: str):
        super().__init__(f"package {key} failed its integrity check")
        self.key = key


class MissingPackage(Exception):
    def __init__(self, key: str):
        super().__init__(f"package {key} is not in the store")
        self.key = key


def _key(key: str) -> str:
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise ValueError("a store key is a lowercase SHA-256 hex digest")
    return key


class PackageStore:
    def __init__(self, root: Path):
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        st = os.lstat(root)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise ValueError(f"the package store must be a real directory, not a link: {root}")
        self.root = root

    def _path(self, key: str) -> Path:
        return self.root / f"{_key(key)}.tgz"

    def put(self, data: bytes) -> str:
        """Store bytes once and return their key. An existing key is verified, never rewritten."""
        if len(data) > MAX_PACKAGE:
            raise ValueError(f"package larger than {MAX_PACKAGE} bytes")
        key = hashlib.sha256(data).hexdigest()
        final = self._path(key)
        if os.path.lexists(final):
            self.get(key)  # IntegrityError if the stored copy was tampered with
            return key
        temp = self.root / f".tmp-{uuid.uuid4().hex}"
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            if hashlib.sha256(_read(temp)).hexdigest() != key:
                raise IntegrityError(key)
            try:
                os.link(temp, final)  # fails if the key exists: never overwrite
            except FileExistsError:
                self.get(key)
                return key
            os.chmod(final, 0o444)
        finally:
            temp.unlink(missing_ok=True)  # the temp name only, never a stored key
        dfd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
        return key

    def get(self, key: str) -> bytes:
        try:
            data = _read(self._path(key))
        except FileNotFoundError:
            raise MissingPackage(key) from None
        if len(data) > MAX_PACKAGE or hashlib.sha256(data).hexdigest() != key:
            raise IntegrityError(key)
        return data

    def has(self, key: str) -> bool:
        return os.path.lexists(self._path(key))

    def keys(self) -> Iterator[str]:
        for name in sorted(os.listdir(self.root)):
            stem = name.removesuffix(".tgz")
            if name.endswith(".tgz") and KEY.fullmatch(stem):
                yield stem

    def verify_all(self) -> dict[str, str]:
        """Every key: "ok" or "mismatch" (the restore test fails on any mismatch)."""
        result = {}
        for key in self.keys():
            try:
                self.get(key)
                result[key] = "ok"
            except (IntegrityError, OSError):
                result[key] = "mismatch"
        return result


def _read(path: Path) -> bytes:
    """Read without following a link, at most one byte over the cap (the caller checks it)."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)  # a FIFO must not block
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise IntegrityError(path.stem)
        return f.read(MAX_PACKAGE + 1)
