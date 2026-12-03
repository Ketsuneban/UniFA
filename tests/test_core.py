import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from unifa.core import (FormatError, atomic_write, catalog, create_native,
                        digest, inspect_file, inspect_native, save_payload, read_payload)


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source = self.root / "hello.txt"
        self.source.write_text("Привет, UniFA")

    def test_exact_module_inventory(self):
        entries = catalog().values()
        self.assertEqual(len(catalog()), 25)
        self.assertEqual(sum(item["kind"] == "application" for item in entries), 21)
        self.assertEqual(sum(item["kind"] == "handler" for item in entries), 4)

    def test_native_round_trip_every_category(self):
        for category in catalog():
            target = self.root / ("sample." + category)
            manifest = create_native(self.source, target, category, {"title": "Пример"})
            self.assertEqual(inspect_file(target)["category"], category)
            self.assertEqual(inspect_native(target)["id"], manifest["id"])
            with zipfile.ZipFile(target) as archive:
                self.assertEqual(archive.read("payload"), self.source.read_bytes())
        self.assertEqual(self.source.read_text(), "Привет, UniFA")

    def test_import_never_overwrites(self):
        with self.assertRaises(FormatError):
            create_native(self.source, self.source, "txt")

    def test_failed_write_preserves_original(self):
        def fail(stream):
            stream.write(b"broken")
            raise RuntimeError("write failure")
        before = self.source.read_bytes()
        with self.assertRaises(RuntimeError):
            atomic_write(self.source, fail)
        self.assertEqual(self.source.read_bytes(), before)
        self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_external_change_blocks_save(self):
        old_digest = digest(self.source)
        self.source.write_text("Changed elsewhere")
        with self.assertRaises(FormatError):
            atomic_write(self.source, lambda stream: stream.write(b"new"), old_digest)
        self.assertEqual(self.source.read_text(), "Changed elsewhere")

    def test_signature_beats_extension(self):
        self.source.write_bytes(b"\x89PNG\r\n\x1a\n")
        self.assertEqual(inspect_file(self.source)["content"], "png")

    def test_corrupt_checksum_rejected(self):
        target = self.root / "bad.art"
        with zipfile.ZipFile(target, "w") as archive:
            archive.writestr("unifa.json", json.dumps({
                "format": "unifa", "schema_version": 1,
                "category": "art", "payload": "payload", "sha256": "0" * 64}))
            archive.writestr("payload", b"tampered")
        with self.assertRaises(FormatError):
            inspect_native(target)

    def test_duplicate_manifest_rejected(self):
        target = self.root / "duplicate.pak"
        with zipfile.ZipFile(target, "w") as archive:
            archive.writestr("unifa.json", "{}")
            archive.writestr("unifa.json", "{}")
        with self.assertRaises(FormatError):
            inspect_native(target)

    def test_future_schema_readable(self):
        target = self.root / "future.txt"
        manifest = {"format": "unifa", "schema_version": 99,
                    "category": "txt", "payload": "payload", "sha256": digest(self.source)}
        with zipfile.ZipFile(target, "w") as archive:
            archive.writestr("unifa.json", json.dumps(manifest))
            archive.write(self.source, "payload")
        self.assertTrue(inspect_native(target)["newer_schema"])

    def test_native_save_preserves_identity_metadata_and_side_objects(self):
        target = self.root / "saved.txt"
        original = create_native(self.source, target, "txt", {"author": "N"})
        with zipfile.ZipFile(target, "a") as archive:
            archive.writestr("preview/image", b"extra")
        save_payload(target, b"updated", digest(target))
        updated = inspect_native(target)
        self.assertEqual(updated["id"], original["id"])
        self.assertEqual(updated["metadata"], original["metadata"])
        self.assertEqual(read_payload(target)[0], b"updated")
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(archive.read("preview/image"), b"extra")

    def test_plain_save_keeps_plain_format(self):
        save_payload(self.source, b"plain text", digest(self.source))
        self.assertEqual(self.source.read_bytes(), b"plain text")


if __name__ == "__main__":
    unittest.main()
