"""Build the separate reserve archive without GTK or imaging modules."""

import gzip
import io
import os
from pathlib import Path
import sys
import tarfile


ROOT = Path(__file__).resolve().parent.parent
MODULES = ("__init__.py", "__main__.py", "api.py", "archives.py", "batch.py", "catalog.json", "core.py",
           "files.py", "formats.py", "local.py", "profile.py", "reserve.py")
LAUNCH = (
    b"#!/usr/bin/env python3\n"
    b"from unifa.reserve import entry\n"
    b"raise SystemExit(entry())\n"
)


def build(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    timestamp = int(os.environ.get("SOURCE_DATE_EPOCH", "0"))
    resources = {"unifa-reserve": (LAUNCH, 0o755),
                 "LICENSE": ((ROOT / "LICENSE").read_bytes(), 0o644),
                 "README.md": ((ROOT / "docs/standalone-and-reserve.md").read_bytes(), 0o644)}
    for module in MODULES:
        resources["unifa/" + module] = ((ROOT / "unifa" / module).read_bytes(), 0o644)
    with path.open("wb") as stream, gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=timestamp) as data:
        with tarfile.open(fileobj=data, mode="w") as archive:
            for name, (payload, mode) in sorted(resources.items()):
                item = tarfile.TarInfo("UniFA-reserve/" + name)
                item.size = len(payload)
                item.mode = mode
                item.mtime = timestamp
                archive.addfile(item, io.BytesIO(payload))
    print(path)


if __name__ == "__main__":
    build(sys.argv[1])
