from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import threading
import unittest

from unifa.files import Cancelled, FileManager
from unifa.local import Denied, LocalRoot


class FileOperations(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "root"
        self.root.mkdir(mode=0o700)
        self.state = self.base / "state"
        self.manager = FileManager(self.root, state=self.state)
        self.addCleanup(self.manager.close)

    def test_create_copy_move_tree_trash_restore_and_conflicts(self):
        self.manager.create("/Documents", directory=True)
        self.manager.create("/Documents/start.txt")
        (self.root / "Documents/start.txt").write_text("Пример", encoding="utf-8")
        self.assertEqual(self.manager.copy("/Documents", "/Archive"), "/Archive")
        self.assertEqual(self.manager.copy("/Documents", "/Archive", conflict="keep-both"), "/Archive (2)")
        self.assertIsNone(self.manager.copy("/Documents", "/Archive", conflict="skip"))
        with self.assertRaises(FileExistsError):
            self.manager.copy("/Documents", "/Archive")
        with self.assertRaises(ValueError):
            self.manager.copy("/Documents", "/Documents/sub")
        self.manager.move("/Archive/start.txt", "/Archive/renamed.txt")
        item = self.manager.trash("/Archive")
        self.assertFalse((self.root / "Archive").exists())
        self.assertEqual(self.manager.trash_items()[0]["path"], "/Archive")
        self.manager.create("/Archive", directory=True)
        with self.assertRaises(FileExistsError):
            self.manager.restore(item)
        self.manager.restore(item, "/Restored")
        self.assertEqual((self.root / "Restored/renamed.txt").read_text(), "Пример")
        self.assertEqual(self.manager.trash_items(), [])
        self.assertEqual(list((self.root / ".unifa-stage").iterdir()), [])

    def test_policy_blocks_links_closed_items_and_subtree_operations(self):
        (self.root / "System").mkdir()
        (self.root / "System/example.txt").write_text("secret")
        (self.root / "alias").symlink_to(self.root / "System")
        os.link(self.root / "System/example.txt", self.root / "hardlink")
        (self.root / "secret.LIK").write_text("password")
        unsafe = self.root / "unsafe"
        unsafe.mkdir()
        (unsafe / ".dax").write_text("protected")
        os.mkfifo(self.root / "fifo")
        self.assertEqual([item["name"] for item in self.manager.list("/", hidden=True)], ["unsafe"])
        for path in ["/System", "/alias/example.txt", "/hardlink", "/secret.LIK", "/fifo"]:
            with self.subTest(path=path), self.assertRaises(OSError):
                self.manager.root.stat(path)
        with self.assertRaises(ValueError):
            self.manager.root.stat("/unsafe/../a")
        for action in (lambda: self.manager.copy("/unsafe", "/copy"),
                       lambda: self.manager.move("/unsafe", "/move"),
                       lambda: self.manager.trash("/unsafe")):
            with self.assertRaises(Denied):
                action()
        self.assertFalse((self.root / "copy").exists())
        self.assertTrue((unsafe / ".dax").exists())
        self.assertEqual(self.manager.search("/", "example"), [])

    def test_cancellation_and_changed_input_keep_original(self):
        data = b"x" * (2 * 1024 * 1024)
        source = self.root / "large"
        source.write_bytes(data)
        cancel = threading.Event()
        with self.assertRaises(Cancelled):
            self.manager.copy("/large", "/copy", cancel=cancel, progress=lambda _: cancel.set())
        self.assertEqual(source.read_bytes(), data)
        self.assertFalse((self.root / "copy").exists())

        def change(count):
            if count == 1024 * 1024:
                with source.open("r+b") as output:
                    output.write(b"y")

        with self.assertRaises(OSError):
            self.manager.copy("/large", "/copy", progress=change)
        self.assertTrue(source.exists())
        self.assertFalse((self.root / "copy").exists())
        self.assertEqual([job["state"] for job in self.manager.jobs()], ["failed", "cancelled"])

    def test_concurrent_no_replace_and_sparse_integrity(self):
        source = self.root / "source.img"
        with source.open("wb") as stream:
            stream.seek(24 * 1024 * 1024)
            stream.write(b"last")
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = [pool.submit(self.manager.copy, "/source.img", "/target.img") for _ in range(2)]
            for result in outcomes:
                try:
                    self.assertEqual(result.result(), "/target.img")
                except FileExistsError:
                    pass
        self.assertCountEqual([row["state"] for row in self.manager.jobs()], ["conflict", "completed"])
        self.assertEqual(self.manager.checksum("/source.img"), self.manager.checksum("/target.img"))
        if source.stat().st_blocks * 512 < source.stat().st_size:
            self.assertLess((self.root / "target.img").stat().st_blocks * 512, source.stat().st_size)

    def test_interrupted_copy_is_never_replayed_automatically(self):
        original = self.root / "source"
        original.write_bytes(b"fixture")
        script = """
import os, sys
from unifa.files import FileManager
with FileManager(sys.argv[1], state=sys.argv[2]) as manager:
    manager.copy('/source', '/copy', progress=lambda _: os._exit(79))
"""
        process = subprocess.run([sys.executable, "-c", script, str(self.root), str(self.state)])
        self.assertEqual(process.returncode, 79)
        self.assertFalse((self.root / "copy").exists())
        self.assertEqual(original.read_bytes(), b"fixture")
        self.manager.create("/another")
        self.assertIn("interrupted", [job["state"] for job in self.manager.jobs()])
        self.manager.copy("/source", "/copy")
        self.assertEqual((self.root / "copy").read_bytes(), original.read_bytes())

    def test_settings_metadata_search_comparison_and_opaque_linux_names(self):
        self.manager.create("/Photos", directory=True)
        self.manager.create("/Second", directory=True)
        path = self.root / "Photos/Example.MD"
        path.write_text("aaa")
        (self.root / "Second/Example.MD").write_text("bbb")
        self.manager.set_setting("hidden", True)
        self.manager.set_setting("start", "/Photos")
        self.assertTrue(self.manager.settings()["hidden"])
        self.assertEqual(self.manager.settings()["start"], "/Photos")
        self.manager.set_metadata("/Photos/Example.MD", ["notes", "notes"], "red", True)
        self.assertEqual(self.manager.metadata("/Photos/Example.MD")["tags"], ["notes"])
        self.assertEqual(self.manager.saved_locations("favorites")[0]["path"], "/Photos/Example.MD")
        self.manager.opened("/Photos/Example.MD")
        self.assertEqual(len(self.manager.saved_locations("recent")), 1)
        self.manager.save_workspace("Examples", ["/Photos", "/Second"])
        self.assertEqual(self.manager.workspaces(), {"Examples": ["/Photos", "/Second"]})
        self.assertEqual(len(self.manager.search("/", "example")), 2)
        self.assertEqual(self.manager.search("/", "example", recursive=False), [])
        self.assertEqual(self.manager.compare("/Photos", "/Second", verify=True)["items"],
                         [{"name": "Example.MD", "difference": "different_content"}])
        strange = os.fsdecode(b"/Photos/binary-name-\xff")
        with open(os.fsencode(self.root) + os.fsencode(strange), "w") as stream:
            stream.write("Linux")
        self.assertIn(strange, [row["path"] for row in self.manager.list("/Photos")])
        self.assertIsNotNone(self.manager.trash(strange))
        item = next(row for row in self.manager.trash_items() if row["path"] == strange)
        self.manager.restore(item["id"])

    def test_reserve_export_and_read_only(self):
        export_path = self.base / "export"
        export_path.mkdir(mode=0o700)
        (self.root / "data").write_bytes(b"export data")
        destination = LocalRoot(export_path)
        self.addCleanup(destination.close)
        self.manager.export_file("/data", destination, "/copy")
        self.assertEqual((export_path / "copy").read_bytes(), b"export data")
        with self.assertRaises(FileExistsError):
            self.manager.export_file("/data", destination, "/copy")
        self.assertTrue((self.root / "data").exists())
        with FileManager(self.root, state=self.state, read_only=True) as guest:
            self.assertEqual(guest.checksum("/data"), self.manager.checksum("/data"))
            for action in (lambda: guest.copy("/data", "/other"),
                           lambda: guest.trash("/data"), lambda: guest.set_setting("hidden", True),
                           lambda: guest.export_file("/data", destination, "/other")):
                with self.assertRaises(Denied):
                    action()

    def test_batch_preview_cycle_and_rollback(self):
        from unittest.mock import patch
        a, b = self.root / "a", self.root / "b"
        a.write_text("A")
        b.write_text("B")
        swap = [["a", "b"], ["b", "a"]]
        self.assertEqual(len(self.manager.plan_rename("/", swap)), 2)
        self.assertEqual(a.read_text(), "A")
        self.manager.rename_batch("/", swap)
        self.assertEqual((a.read_text(), b.read_text()), ("B", "A"))
        last = next(self.manager.jobs())
        self.assertEqual(len(self.manager.get_job_plan(last["id"])), 2)
        with self.assertRaises(FileExistsError):
            self.manager.plan_rename("/", [["a", "b"]])

        from unifa.batch import rename_new
        calls = 0

        def fail_once(*args):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("fixture: commit error")
            return rename_new(*args)
        with patch("unifa.batch.rename_new", side_effect=fail_once):
            with self.assertRaises(OSError):
                self.manager.rename_batch("/", swap)
        self.assertEqual((a.read_text(), b.read_text()), ("B", "A"))
        self.assertEqual(list((self.root / ".unifa-stage").iterdir()), [])

    def test_scoped_search_filters(self):
        self.manager.create("/Documents", directory=True)
        (self.root / "Documents/attic.md").write_text("12345")
        (self.root / "Documents/attic.txt").write_text("ABCDEFG")
        self.manager.set_metadata("/Documents/attic.md", ["release"], "blue", False)
        result = self.manager.search("/", filters={"extension": "md", "min_bytes": 4,
                                                   "max_bytes": 6, "tag": "release", "color": "blue"})
        self.assertEqual([x["name"] for x in result], ["attic.md"])
        self.assertEqual(self.manager.search("/", filters={"category": "txt"}, recursive=False), [])
        with self.assertRaises(ValueError):
            self.manager.search("/", "attic", filters={"max_bytes": 1, "min_bytes": 9})

    def test_interleaved_root_enumeration_is_independent(self):
        names = {f"file-{index:04}-long-fixture-name" for index in range(1200)}
        for name in names:
            (self.root / name).touch()
        first = self.manager.root.iter_directory("/")
        second = self.manager.root.iter_directory("/")
        first_names = {next(first)["name"]}
        second_names = {next(second)["name"]}
        first_names.update(row["name"] for row in first)
        second_names.update(row["name"] for row in second)
        self.assertEqual(first_names, names)
        self.assertEqual(second_names, names)
