import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from Tools.release.verify_guest_release import verify


class GuestReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.ref = "a" * 40
        self.stack = self.root / "stack.json"
        self.manifest = {
            "source": self.ref,
            "image": "ghcr.io/stephenlclarke/containerization/vminit@sha256:" + "b" * 64,
            "build": "https://github.com/stephenlclarke/containerization/actions/runs/123",
        }
        self.rootfs = self.root / "init.rootfs.tar.gz"
        self.rootfs.write_bytes(b"release fixture")
        self.write_pins()

    def write_pins(self) -> None:
        metadata = json.dumps(self.manifest).encode()
        (self.root / "guest-runtime.json").write_bytes(metadata)
        component = {
            "repository": "stephenlclarke/containerization",
            "ref": self.ref,
            "guestRuntime": {
                "manifestSHA256": hashlib.sha256(metadata).hexdigest(),
                "rootfsSHA256": hashlib.sha256(self.rootfs.read_bytes()).hexdigest(),
            },
        }
        self.stack.write_text(json.dumps({"components": {"containerization": component}}))

    def test_returns_producer_run(self) -> None:
        self.assertEqual(verify(self.stack, self.ref, self.root), "123")

    def test_rejects_changed_bytes(self) -> None:
        for name in ("guest-runtime.json", "init.rootfs.tar.gz"):
            with self.subTest(name=name):
                self.write_pins()
                (self.root / name).write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    verify(self.stack, self.ref, self.root)

    def test_even_hash_matched_metadata_must_name_the_pinned_producer(self) -> None:
        for field, bad in (
            ("source", "b" * 40),
            ("image", "ghcr.io/stephenlclarke/containerization/vminit:latest"),
            ("build", "https://github.com/apple/containerization/actions/runs/123"),
        ):
            with self.subTest(field=field):
                original = self.manifest[field]
                self.manifest[field] = bad
                self.write_pins()
                with self.assertRaises(ValueError):
                    verify(self.stack, self.ref, self.root)
                self.manifest[field] = original
