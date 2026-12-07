import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from unifa import formats
from unifa.files import FileManager
from unifa.thumbnails import thumbnail


class FormatTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "root"
        self.root.mkdir(mode=0o700)
        self.manager = FileManager(self.root, state=self.base / "state")
        self.addCleanup(self.manager.close)

    def test_assignments_are_distinct_from_codec_support(self):
        for suffix, purpose in formats.TYPES.items():
            with self.subTest(suffix=suffix, purpose=purpose):
                self.assertEqual(formats.category("fixture." + suffix), suffix)
        self.assertEqual(formats.category("fixture.unregistered"), "tim")
        self.assertEqual(formats.category("photo.jpeg"), "art")
        self.assertEqual(formats.display_name("payload.run", extensions=True), "payload.run")
        self.assertEqual(formats.display_name("installer.app", extensions=True), "installer")
        iso = bytearray(65536)
        iso[32769:32774] = b"CD001"
        (self.root / "native.iso").write_bytes(iso)
        self.assertTrue(formats.inspect(self.manager.root, "/native.iso")["matches_extension"])
        (self.root / "pretend.png").write_bytes(b"%PDF-1.6")
        self.assertFalse(formats.inspect(self.manager.root, "/pretend.png")["matches_extension"])

    def test_web_archive_with_and_without_entry_and_malformed_paths(self):
        for index, name in enumerate(("index.html", "pages/help.html", "../index.html", "folder\\index.html")):
            filename = f"pack{index}.web"
            with zipfile.ZipFile(self.root / filename, "w") as archive:
                archive.writestr(name, "<script>throw 'not executed'</script>")
            if index < 2:
                result = formats.inspect(self.manager.root, "/" + filename)
                self.assertEqual(result["web_default"], "index.html" if index == 0 else None)
                self.assertEqual(result["web_entries"], [name])
            else:
                with self.assertRaises(ValueError):
                    formats.inspect(self.manager.root, "/" + filename)
        (self.root / "truncated.web").write_bytes(b"PK\x03\x04\x00")
        with self.assertRaises(ValueError):
            formats.inspect(self.manager.root, "/truncated.web")

    def test_external_intake_is_retained_and_never_admitted(self):
        attachment = self.base / "Download.run"
        attachment.write_text("#!/bin/sh\nexit 1\n")
        verdict = formats.hold_external(self.manager.root, attachment)
        self.assertEqual(verdict["status"], "held")
        self.assertEqual(verdict["policy"], "unavailable")
        self.assertEqual(list(self.manager.root.iter_directory("/", hidden=True)), [])
        with self.assertRaises(PermissionError):
            self.manager.root.stat("/.unifa-intake/" + verdict["id"])
        staged = self.root / ".unifa-intake" / verdict["id"]
        self.assertEqual(staged.read_bytes(), attachment.read_bytes())
        self.assertEqual(staged.stat().st_mode & 0o777, 0o400)

    def test_plain_text_preview_is_bounded_and_inactive(self):
        text = self.root / "test.txt"
        text.write_text("<svg><script>no execution</script></svg>")
        self.assertIn("<script>", formats.preview_text(self.manager.root, "/test.txt"))
        text.write_bytes(b"a" * (formats.HEADER + 1))
        with self.assertRaises(ValueError):
            formats.preview_text(self.manager.root, "/test.txt")

    def test_png_jpeg_and_sandbox(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow unavailable")
        for suffix in ("png", "jpg"):
            picture = self.root / ("fixture." + suffix)
            Image.new("RGB", (240, 160), "red").save(picture)
            width, height, pixels = thumbnail(self.manager.root, "/" + picture.name, 96)
            self.assertEqual((width, height, len(pixels)), (96, 64, 96 * 64 * 3))
        (self.root / "broken.png").write_bytes(b"%PDF-1.5")
        self.assertIsNone(thumbnail(self.manager.root, "/broken.png"))
        code = """
import os, socket
from unifa.thumbnail_worker import limit_worker
limit_worker()
for operation in (lambda: os.open('/etc/passwd', os.O_RDONLY), socket.socket):
    try:
        operation()
    except PermissionError:
        pass
    else:
        os._exit(1)
os._exit(0)
"""
        result = subprocess.run([sys.executable, "-c", code])
        self.assertEqual(result.returncode, 0)

    def test_zip_copy_publish_and_refuse_protected_members(self):
        (self.root / "sample").mkdir()
        (self.root / "sample/empty").mkdir()
        (self.root / "sample/a.txt").write_text("Архив")
        self.manager.pack_zip(["/sample"], "/sample.pak")
        self.manager.extract_zip("/sample.pak", "/unpacked")
        self.assertEqual((self.root / "unpacked/sample/a.txt").read_text(), "Архив")
        self.assertTrue((self.root / "unpacked/sample/empty").is_dir())
        with self.assertRaises(FileExistsError):
            self.manager.extract_zip("/sample.pak", "/unpacked")
        self.assertEqual(list((self.root / ".unifa-stage").iterdir()), [])
        for name in ("System/test", "project/secrets.lik", "../escape"):
            with zipfile.ZipFile(self.root / "blocked.zip", "w") as archive:
                archive.writestr(name, "deny")
            with self.assertRaises((ValueError, PermissionError)):
                self.manager.extract_zip("/blocked.zip", "/must-not-exist")
            self.assertFalse((self.root / "must-not-exist").exists())
