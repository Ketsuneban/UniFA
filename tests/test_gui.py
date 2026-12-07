"""Desktop tests drive actual GTK widgets and isolated files."""

import os
from pathlib import Path
import tempfile
import time
import unittest


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"), "No graphical session")
class GuiTests(unittest.TestCase):
    def test_tab_navigation_gallery_and_real_file_operations(self):
        from unifa.browser import Application, Gtk, GLib
        from unifa.files import FileManager

        def wait_until(predicate):
            limit = time.monotonic() + 6
            context = GLib.MainContext.default()
            while time.monotonic() < limit:
                while context.pending():
                    context.iteration(False)
                if predicate():
                    return
                time.sleep(.01)
            self.fail("GTK did not reach expected state")

        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "root"
            root.mkdir(mode=0o700)
            with FileManager(root, state=base / "state") as manager:
                manager.create("/Photos", directory=True)
                manager.create("/Documents", directory=True)
                (root / "Photos/notes.txt").write_text("Notes")
                app = Application(manager)
                app.register()
                window = app.window("/")
                try:
                    wait_until(lambda: len(window.tab().entries) == 2)
                    path = Gtk.TreePath.new_from_indices([1])
                    window.tab().tree.row_activated(path, window.tab().tree.get_column(0))
                    wait_until(lambda: window.tab().path == "/Photos" and len(window.tab().entries) == 1)
                    self.assertEqual(window.tab().stack.get_visible_child_name(), "gallery")
                    window.tab().gallery.select_path(Gtk.TreePath.new_from_indices([0]))
                    window.actions["Копировать"].clicked()
                    original = window.tab()
                    window.new_tab()
                    window.go("/Documents")
                    wait_until(lambda: window.tab().path == "/Documents" and not window.tab().entries)
                    window.actions["Вставить"].clicked()
                    wait_until(lambda: (root / "Documents/notes.txt").exists()
                               and not window.working and len(window.tab().entries) == 1)
                    self.assertEqual((root / "Documents/notes.txt").read_text(), "Notes")
                    self.assertEqual(original.path, "/Photos")
                    window.address.set_text("/")
                    window.address.emit("activate")
                    wait_until(lambda: len(window.tab().entries) == 2)
                    window.search.set_text("notes")
                    window.search.emit("activate")
                    wait_until(lambda: len(window.tab().entries) == 2 and
                               all(entry["name"] == "notes.txt" for entry in window.tab().entries))
                    self.assertTrue(window.tab().location_column.get_visible())
                    other = app.window("/Photos")
                    try:
                        self.assertEqual(len(app.get_windows()), 2)
                    finally:
                        other.destroy()
                finally:
                    window.destroy()
                    app.pool.shutdown(wait=True, cancel_futures=True)
                    app.thumbnails.shutdown(wait=True, cancel_futures=True)

    def test_reserve_graphical_uses_shared_files_without_gtk_import(self):
        import subprocess
        import sys
        script = """
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unifa.files import FileManager
from unifa.reserve import Reserve, graphical
with TemporaryDirectory() as tmp:
    base = Path(tmp)
    root = base / 'root'
    root.mkdir(mode=0o700)
    try:
        import tkinter
    except ImportError:
        sys.exit(77)
    with FileManager(root, state=base / 'state') as manager:
        shell = Reserve(manager)
        shell.action('mkdir', 'Prepared')
        w = graphical(shell, start=False)
        w.update()
        assert 'gi' not in sys.modules
        assert (root / 'Prepared').is_dir()
        w.destroy()
"""
        result = subprocess.run([sys.executable, "-c", script], timeout=15)
        if result.returncode == 77:
            self.skipTest("Tk unavailable")
        self.assertEqual(result.returncode, 0)
