"""Build a real Type-2 AppImage for the Ubuntu/Zorin desktop platform."""

import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from unifa import RELEASE_TAG

TOOL_HASHES = {
    "x86_64": "ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0",
    "aarch64": "f0837e7448a0c1e4e650a93bb3e85802546e60654ef287576f46c71c126a9158",
}
RUNTIME_HASHES = {
    "x86_64": "2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d",
    "aarch64": "00cbdfcf917cc6c0ff6d3347d59e0ca1f7f45a6df1a428a0d6d8a78664d87444",
}


def download(url, output, digest):
    maximum = 32 * 1024 * 1024
    with urllib.request.urlopen(url, timeout=60) as response:
        payload = response.read(maximum + 1)
    if len(payload) > maximum or hashlib.sha256(payload).hexdigest() != digest:
        raise RuntimeError(f"Контрольная сумма {output.name} не совпадает")
    output.write_bytes(payload)


def build(destination):
    architecture = platform.machine()
    if architecture not in TOOL_HASHES:
        raise RuntimeError("Архитектура не поддерживается")
    destination = Path(destination).absolute()
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        temporary = Path(temporary)
        appdir = temporary / "UniFA.AppDir"
        library = appdir / "usr/lib/unifa/unifa"
        library.parent.mkdir(parents=True)
        shutil.copytree(ROOT / "unifa", library, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        shutil.copyfile(ROOT / "LICENSE", appdir / "LICENSE")
        (appdir / "unifa.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=UniFA\nExec=AppRun\nIcon=unifa\nCategories=Utility;\n")
        (appdir / "unifa.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><rect width="64" height="64" rx="12" fill="#ad172e"/><path d="M20 16v23c0 14 24 14 24 0V16" stroke="white" stroke-width="6" fill="none"/></svg>')
        (appdir / ".DirIcon").symlink_to("unifa.svg")
        launcher = appdir / "AppRun"
        launcher.write_text('''#!/bin/sh
set -eu
appdir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
export PYTHONPATH="$appdir/usr/lib/unifa${PYTHONPATH:+:$PYTHONPATH}"
if [ "$#" -eq 0 ]; then
    set -- gui
fi
exec /usr/bin/python3 -m unifa "$@"
''')
        launcher.chmod(0o755)
        tool = temporary / "appimagetool.AppImage"
        url = f"https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-{architecture}.AppImage"
        download(url, tool, TOOL_HASHES[architecture])
        runtime = temporary / "runtime"
        download(f"https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-{architecture}",
                 runtime, RUNTIME_HASHES[architecture])
        tool.chmod(0o755)
        subprocess.run([str(tool), "--appimage-extract"], cwd=temporary, check=True, stdout=subprocess.DEVNULL)
        artifact = destination / f"UniFA-{RELEASE_TAG.removeprefix('v')}-{architecture}.AppImage"
        environment = dict(os.environ, ARCH=architecture)
        subprocess.run([str(temporary / "squashfs-root/AppRun"), "--runtime-file", str(runtime),
                        str(appdir), str(artifact)],
                       env=environment, check=True)
    print(artifact)


if __name__ == "__main__":
    build(sys.argv[1])
