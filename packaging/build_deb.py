"""Build a development deb with explicit distro runtime dependencies."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from unifa import PACKAGE_VERSION


def build(destination):
    destination = Path(destination).absolute()
    destination.mkdir(parents=True, exist_ok=True)
    architecture = subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip()
    if architecture not in {"amd64", "arm64"}:
        raise RuntimeError("Поддерживаются amd64 и arm64")
    with tempfile.TemporaryDirectory() as temporary:
        stage = Path(temporary)
        library = stage / "usr/lib/unifa/unifa"
        library.parent.mkdir(parents=True)
        shutil.copytree(ROOT / "unifa", library, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        binaries = stage / "usr/bin"
        binaries.mkdir(parents=True)
        launcher = binaries / "unifa"
        launcher.write_text('#!/usr/bin/python3\nimport sys\nsys.path.insert(0, "/usr/lib/unifa")\nfrom unifa.__main__ import main\nraise SystemExit(main())\n')
        launcher.chmod(0o755)
        for source, target in [
            ("unifa.service", "usr/lib/systemd/user/unifa.service"),
            ("unifa.desktop", "usr/share/applications/io.github.Ketsuneban.UniFA.desktop"),
            ("unifa-background.desktop", "etc/xdg/autostart/unifa-background.desktop"),
        ]:
            path = stage / target
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / "packaging" / source, path)
        docs = stage / "usr/share/doc/unifa"
        docs.mkdir(parents=True)
        shutil.copyfile(ROOT / "LICENSE", docs / "copyright")
        control = stage / "DEBIAN"
        control.mkdir()
        (control / "control").write_text(
            f"Package: unifa\nVersion: {PACKAGE_VERSION}\n"
            f"Architecture: {architecture}\n"
            "Maintainer: UniFA contributors <noreply@github.com>\n"
            "Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-3.0, librsvg2-common, shared-mime-info, desktop-file-utils, pkexec\n"
            "Section: utils\nPriority: optional\n"
            "Description: UniFA development shell and native file core\n"
            " Initial implementation with text editing and file inspection.\n")
        artifact = destination / f"unifa_{PACKAGE_VERSION}_{architecture}.deb"
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(stage), str(artifact)], check=True)
    print(artifact)


if __name__ == "__main__":
    build(sys.argv[1])
