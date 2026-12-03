import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from unifa.core import FormatError
from unifa.updates import checksum_for, install_release, latest_release, version_key


class Response:
    url = "https://release-assets.githubusercontent.com/package"

    def __init__(self, data):
        import io
        self.stream = io.BytesIO(data)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.stream.close()

    def read(self, size):
        return self.stream.read(size)


class UpdateTests(unittest.TestCase):
    def test_numeric_version_order(self):
        self.assertGreater(version_key("v0.10-3D-26"), version_key("v0.2-30N-26"))
        self.assertGreater(version_key("v0.1-3D-26"), version_key("v0.1-30N-26"))

    def test_current_release_does_not_update_itself(self):
        with patch("unifa.updates.fetch", return_value=b'[{"tag_name":"v0.1-3D-26"}]'):
            self.assertIsNone(latest_release())

    def test_checked_appimage_replacement_and_corruption(self):
        tag = "v0.2-3D-26"
        name = "UniFA-0.2-3D-26-x86_64.AppImage"
        release = {"tag_name": tag, "assets": [{"name": asset,
                   "browser_download_url": f"https://github.com/Ketsuneban/UniFA/releases/download/{tag}/{asset}"}
                   for asset in ["SHA256SUMS", name]]}
        with tempfile.TemporaryDirectory() as temporary:
            image = Path(temporary) / "UniFA.AppImage"
            image.write_bytes(b"old")
            image.chmod(0o755)
            manifest = (hashlib.sha256(b"new").hexdigest() + "  " + name + "\n").encode()
            with patch.dict("os.environ", {"APPIMAGE": str(image)}), \
                 patch("platform.machine", return_value="x86_64"), \
                 patch("unifa.updates.fetch", return_value=manifest):
                with patch("urllib.request.urlopen", return_value=Response(b"bad")):
                    with self.assertRaises(FormatError):
                        install_release(release)
                    self.assertEqual(image.read_bytes(), b"old")
                with patch("urllib.request.urlopen", return_value=Response(b"new")):
                    install_release(release)
                    self.assertEqual(image.read_bytes(), b"new")
                    self.assertEqual(image.stat().st_mode & 0o777, 0o755)
