"""Run with a graphical session or xvfb-run on build machines."""

import os
from pathlib import Path
import tempfile
import unittest


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"), "No graphical session")
class GuiTests(unittest.TestCase):
    def test_native_edit_and_duplicate_tab(self):
        from unifa.gui import Application, Document, Window
        from unifa.core import create_native, inspect_native, read_payload
        application = Application()
        application.register()
        window = Window(application)
        try:
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                original = root / "original.txt"
                original.write_text("Привет")
                native = root / "native.txt"
                manifest = create_native(original, native, "txt", {"author": "N"})
                document = Document(native)
                self.assertFalse(document.editor.get_editable())
                document.buffer.set_text("Новый текст")
                document.save(document.save_button)
                self.assertEqual(read_payload(native)[0].decode(), "Новый текст")
                self.assertEqual(inspect_native(native)["id"], manifest["id"])
                self.assertEqual(inspect_native(native)["metadata"], {"author": "N"})
                window.open_file(native)
                window.open_file(native)
                self.assertEqual(window.notebook.get_n_pages(), 2)
        finally:
            window.destroy()
