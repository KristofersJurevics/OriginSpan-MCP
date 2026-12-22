"""Capture budgets and identity checks against synthetic byte streams only."""
from dataclasses import dataclass, replace
from hashlib import sha256
from io import BytesIO
import stat
import unittest
from unittest.mock import patch

from diamond_mcp import capture_bounds as cb


@dataclass(frozen=True)
class Info:
    st_size: int
    st_dev: int = 1
    st_ino: int = 2
    st_mtime_ns: int = 3
    st_ctime_ns: int = 4
    st_birthtime_ns: int = 4
    st_mode: int = stat.S_IFREG | 0o600


class CaptureStreamTests(unittest.TestCase):
    def test_stable_file_exact_quota_and_digest(self):
        source, output = BytesIO(b"fixture"), BytesIO()
        before = Info(7)
        observed = []
        digest, size = cb.capture_stream(source, output, before, expected=before,
            max_bytes=7, min_free=10, free_space=lambda: 100, check=lambda: observed.append(1))
        self.assertEqual((digest, size), (sha256(b"fixture").hexdigest(), 7))
        self.assertEqual(output.getvalue(), b"fixture")
        self.assertGreaterEqual(len(observed), 2)
        cb.verify_identity(before, before, before, size)

    def test_growth_is_bounded_and_never_written_past_observed_size(self):
        class RecordingSource(BytesIO):
            def __init__(self, body):
                super().__init__(body)
                self.read_sizes = []
            def read(self, n=-1):
                self.read_sizes.append(n)
                return super().read(n)
        with patch.object(cb, "CHUNK_BYTES", 4):
            source, output = RecordingSource(b"fixture-extended"), BytesIO()
            with self.assertRaisesRegex(ValueError, "Source changed"):
                cb.capture_stream(source, output, Info(7), max_bytes=7)
            self.assertEqual(source.read_sizes, [4, 4])
            self.assertEqual(output.getvalue(), b"fixt")
            self.assertLessEqual(source.tell(), 8)

    def test_quota_and_replaced_descriptor_fail_before_any_read(self):
        for expected, limit, message in [
            (Info(7), 6, "source quota"),
            (Info(7, st_ino=99), 7, "Source changed"),
            (Info(7, st_dev=99), 7, "Source changed"),
        ]:
            source, output = BytesIO(b"fixture"), BytesIO()
            with self.assertRaisesRegex(ValueError, message):
                cb.capture_stream(source, output, Info(7), expected=expected, max_bytes=limit)
            self.assertEqual(source.tell(), 0)
            self.assertEqual(output.getvalue(), b"")

    def test_shrink_or_premature_eof_is_not_a_valid_capture(self):
        with self.assertRaisesRegex(ValueError, "Source changed"):
            cb.capture_stream(BytesIO(b"short"), BytesIO(), Info(7))

    def test_free_space_reserve_checked_before_each_write(self):
        available = iter([100, 100, 11])
        with patch.object(cb, "CHUNK_BYTES", 4):
            source, output = BytesIO(b"fixture"), BytesIO()
            with self.assertRaisesRegex(ValueError, "free-space reserve"):
                cb.capture_stream(source, output, Info(7), min_free=10,
                    free_space=lambda: next(available))
            self.assertEqual(output.getvalue(), b"fixt")

    def test_zero_remaining_quota_and_empty_file_are_explicit(self):
        digest, size = cb.capture_stream(BytesIO(b""), BytesIO(), Info(0), max_bytes=0)
        self.assertEqual((digest, size), (sha256(b"").hexdigest(), 0))
        with self.assertRaisesRegex(ValueError, "source quota"):
            cb.capture_stream(BytesIO(b"x"), BytesIO(), Info(1), max_bytes=0)

    def test_post_identity_cannot_ignore_device_inode_size_or_timestamps(self):
        before = Info(7)
        for changed in [
            replace(before, st_dev=99), replace(before, st_ino=99),
            replace(before, st_size=8), replace(before, st_mtime_ns=99),
            replace(before, st_ctime_ns=99, st_birthtime_ns=99),
            replace(before, st_mode=stat.S_IFLNK | 0o600),
        ]:
            with self.assertRaises(ValueError):
                cb.verify_identity(before, changed, before, 7)
            with self.assertRaises(ValueError):
                cb.verify_identity(before, before, changed, 7)
        with self.assertRaisesRegex(ValueError, "Source changed"):
            cb.verify_identity(before, replace(before, st_ctime_ns=99), before, 7)
        with self.assertRaisesRegex(ValueError, "Source changed"):
            cb.verify_identity(before, before, before, 6)

    def test_windows_path_birthtime_and_handle_ctime_are_distinct(self):
        # CPython 3.12+ Windows stat(path) reports birthtime as ctime,
        # while fstat(fd) exposes last metadata change. Cross-API comparison
        # must use birthtime, but two handle observations still check ctime.
        path = Info(7, st_ctime_ns=4, st_birthtime_ns=4)
        handle = replace(path, st_ctime_ns=9)
        with patch.object(cb, "_WINDOWS", True):
            self.assertEqual(cb.capture_stream(BytesIO(b"fixture"), BytesIO(),
                handle, expected=path)[1], 7)
            cb.verify_identity(handle, handle, path, 7)
            for changed in [
                replace(path, st_dev=99), replace(path, st_ino=99),
                replace(path, st_size=8), replace(path, st_mtime_ns=99),
                replace(path, st_birthtime_ns=99),
                replace(path, st_mode=stat.S_IFLNK | 0o600),
            ]:
                with self.assertRaises(ValueError):
                    cb.capture_stream(BytesIO(b"fixture"), BytesIO(),
                        handle, expected=changed)
                with self.assertRaises(ValueError):
                    cb.verify_identity(handle, handle, changed, 7)
            with self.assertRaisesRegex(ValueError, "Source changed"):
                cb.verify_identity(handle, replace(handle, st_ctime_ns=10), path, 7)

    def test_lease_failure_and_short_write_are_not_valid_capture(self):
        source, output = BytesIO(b"fixture"), BytesIO()
        def cancelled():
            raise RuntimeError("synthetic lease lost")
        with self.assertRaisesRegex(RuntimeError, "synthetic lease lost"):
            cb.capture_stream(source, output, Info(7), check=cancelled)
        self.assertEqual(source.tell(), 0)
        self.assertEqual(output.getvalue(), b"")
        class ShortWriter(BytesIO):
            def write(self, data):
                return super().write(data[:1])
        with self.assertRaisesRegex(OSError, "Incomplete content storage write"):
            cb.capture_stream(BytesIO(b"fixture"), ShortWriter(), Info(7))


class BlobStoreIntegrationTests(unittest.TestCase):
    """Requires writable synthetic temp dir, installed source dependencies."""

    def test_growth_cleanup_and_stable_dedupe_never_delete_published_blob(self):
        from pathlib import Path
        import tempfile
        from diamond_mcp.pipeline import BlobStore

        with tempfile.TemporaryDirectory(prefix="originspan-capture-fixture-") as directory:
            root = Path(directory).resolve(strict=True)
            source = root / "fixture.py"
            source.write_bytes(b"fixture")
            store = BlobStore(root / "state")
            expected = source.stat(follow_symlinks=False)
            changed = False
            def grow():
                nonlocal changed
                if not changed:
                    changed = True
                    with source.open("ab") as output:
                        output.write(b"-growth")
            with self.assertRaisesRegex(ValueError, "Source changed"):
                store.capture(source, grow, allowed_root=root,
                    expected=expected, max_bytes=expected.st_size)
            self.assertEqual(list(store.root.rglob("*")), [])
            source.write_bytes(b"fixture")
            digest, size = store.capture(source, allowed_root=root, max_bytes=7)
            self.assertEqual(size, 7)
            self.assertEqual(store.path(digest).read_bytes(), b"fixture")
            with self.assertRaisesRegex(ValueError, "source quota"):
                store.capture(source, allowed_root=root, max_bytes=6)
            self.assertEqual(store.path(digest).read_bytes(), b"fixture")
            self.assertEqual(list(store.root.glob("pending-*")), [])
            self.assertEqual(store.capture(source, allowed_root=root, max_bytes=7), (digest, size))
            self.assertEqual(list(store.root.glob("pending-*")), [])

    def test_canonical_root_does_not_authorize_same_prefix_sibling(self):
        from pathlib import Path
        import tempfile
        from diamond_mcp.pipeline import BlobStore

        with tempfile.TemporaryDirectory(prefix="originspan-capture-fixture-") as directory:
            base = Path(directory).resolve(strict=True)
            root = base / "approved"
            root.mkdir()
            sibling = base / "approved-other"
            sibling.mkdir()
            source = sibling / "fixture.py"
            source.write_bytes(b"fixture")
            store = BlobStore(base / "state")
            with self.assertRaisesRegex(PermissionError, "escaped its approved root"):
                store.capture(source, allowed_root=root, max_bytes=7)
            self.assertEqual(list(store.root.rglob("*")), [])

    def test_replaced_path_cannot_publish_original_open_handle(self):
        import os
        from pathlib import Path
        import tempfile
        from diamond_mcp.pipeline import BlobStore

        if os.name != "posix" or not Path("/proc/self/fd").is_dir():
            self.skipTest("open-file replacement fixture requires Linux handle path support")
        with tempfile.TemporaryDirectory(prefix="originspan-capture-fixture-") as directory:
            root = Path(directory).resolve(strict=True)
            source = root / "fixture.py"
            source.write_bytes(b"fixture")
            store = BlobStore(root / "state")
            expected = source.stat(follow_symlinks=False)
            swapped = False
            def replace_path():
                nonlocal swapped
                if not swapped:
                    swapped = True
                    source.rename(root / "old.py")
                    source.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "Source changed"):
                store.capture(source, replace_path, allowed_root=root,
                    expected=expected, max_bytes=7)
            self.assertEqual(list(store.root.rglob("*")), [])
