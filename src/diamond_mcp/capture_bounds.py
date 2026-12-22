"""Bounded capture primitives for a caller-owned regular-file descriptor.

No filesystem traversal, parser, database or network dependency. The caller
owns the opened descriptor and a unique pending output, and verifies pathname
and authorized-root identity before content-addressed placement.
"""
from __future__ import annotations

import hashlib
import os
import stat

CHUNK_BYTES = 1024 * 1024
CHANGED = "Source changed during capture; retry on a stable source"
QUOTA = "Operator source quota reached; increase quota explicitly or reduce scope"
RESERVE = "Content storage free-space reserve reached"
_WINDOWS = os.name == "nt"


def identity(info):
    """Metadata that must remain stable across the observed path/opened handle."""
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns, stat.S_IFMT(info.st_mode))


def path_identity(info):
    """Compare path stat with handle fstat using their shared timestamp fields.

    CPython on Windows exposes creation time as path st_ctime, but handle
    st_ctime reports last metadata change. Both expose st_birthtime_ns.
    Keep exact handle ctime checks separately for changes during capture.
    """
    if not _WINDOWS:
        return identity(info)
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_birthtime_ns, stat.S_IFMT(info.st_mode))


def regular(info):
    if not stat.S_ISREG(info.st_mode) or info.st_size < 0:
        raise ValueError("Non-regular source is not authorized")


def capture_stream(stream, output, before, *, expected=None, max_bytes=None,
                   min_free=0, free_space=None, check=lambda: None):
    """Hash/write no more than the observed regular-file size and remaining quota.

    Read at most one extra byte as a growth probe, never write that byte, and
    reject premature EOF. The caller must still verify descriptor/path identity
    after flushing and before atomic content-addressed placement.
    """
    regular(before)
    if expected is not None:
        regular(expected)
        if path_identity(expected) != path_identity(before):
            raise ValueError(CHANGED)
    if max_bytes is not None and (type(max_bytes) is not int or max_bytes < 0):
        raise ValueError(QUOTA)
    if type(min_free) is not int or min_free < 0:
        raise ValueError("Invalid content storage reserve")
    if max_bytes is not None and before.st_size > max_bytes:
        raise ValueError(QUOTA)
    if free_space is None and min_free:
        raise ValueError("Content storage reserve checker required")
    if free_space is not None and free_space() < min_free + before.st_size:
        raise ValueError(RESERVE)
    size = 0
    digest = hashlib.sha256()
    while True:
        check()
        remaining = before.st_size - size
        data = stream.read(min(CHUNK_BYTES, remaining + 1))
        if not data:
            break
        if len(data) > remaining:
            raise ValueError(CHANGED)
        if max_bytes is not None and size + len(data) > max_bytes:
            raise ValueError(QUOTA)
        if free_space is not None and free_space() < min_free + len(data):
            raise ValueError(RESERVE)
        if output.write(data) != len(data):
            raise OSError("Incomplete content storage write")
        digest.update(data)
        size += len(data)
    if size != before.st_size:
        raise ValueError(CHANGED)
    return digest.hexdigest(), size


def verify_identity(before, after, linked, size):
    """Reject same-size metadata changes, deleted/replaced paths and short reads."""
    regular(before)
    regular(after)
    regular(linked)
    if (size != before.st_size or identity(before) != identity(after)
            or path_identity(before) != path_identity(linked)):
        raise ValueError(CHANGED)
