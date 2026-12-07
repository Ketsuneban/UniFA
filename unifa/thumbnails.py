"""Raster thumbnail transport. GTK receives only checked RGB bytes."""

import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from .formats import file_stream

MAX_BYTES = 12 * 1024 * 1024


def thumbnail(root, path, edge=128):
    if not 32 <= edge <= 192:
        raise ValueError("Недопустимый размер миниатюры")
    with file_stream(root, path) as (source, name, size):
        if Path(name).suffix.casefold() not in {".png", ".jpg", ".jpeg"} or size > MAX_BYTES:
            return None
        worker = Path(__file__).with_name("thumbnail_worker.py")
        with tempfile.TemporaryFile() as output:
            try:
                result = subprocess.run(
                    [sys.executable, "-I", str(worker), str(edge)], stdin=source,
                    stdout=output, stderr=subprocess.DEVNULL, timeout=4, check=False,
                    env={"PATH": os.defpath, "LC_ALL": "C.UTF-8"})
            except subprocess.TimeoutExpired:
                return None
            if result.returncode:
                return None
            output.seek(0)
            pixels = output.read(5 + 3 * edge * edge)
    if len(pixels) < 4:
        return None
    width, height = struct.unpack(">HH", pixels[:4])
    if not 1 <= width <= edge or not 1 <= height <= edge or len(pixels) != 4 + width * height * 3:
        return None
    return width, height, pixels[4:]
