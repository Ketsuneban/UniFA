from pathlib import Path
import tempfile
import unittest

from unifa.integration import APP_ID, disable, enable, locations
from unifa.core import FormatError


class IntegrationTests(unittest.TestCase):
    def test_round_trip_preserves_previous_files_and_associations(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            data, journal = locations(home)
            desktop = data / ("applications/" + APP_ID + ".desktop")
            desktop.parent.mkdir(parents=True)
            desktop.write_text("previous entry")
            associations = home / ".config/mimeapps.list"
            associations.parent.mkdir()
            associations.write_text("[Default Applications]\ntext/plain=old.desktop\n")
            enable(home)
            self.assertIn("Exec=", desktop.read_text())
            disable(home)
            self.assertEqual(desktop.read_text(), "previous entry")
            self.assertIn("text/plain=old.desktop", associations.read_text())
            self.assertFalse(journal.exists())
            disable(home)

    def test_external_change_survives_disable(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            enable(home)
            data, journal = locations(home)
            desktop = data / ("applications/" + APP_ID + ".desktop")
            desktop.write_text("external change")
            with self.assertRaises(FormatError):
                disable(home)
            self.assertEqual(desktop.read_text(), "external change")
            self.assertTrue(journal.exists())
