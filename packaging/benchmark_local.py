"""Measure standalone file operations in disposable directories."""

import argparse
import json
from pathlib import Path
import resource
import statistics
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from unifa.files import FileManager


def durations(task, count):
    result = []
    for _ in range(count):
        mark = time.perf_counter()
        task()
        result.append(round((time.perf_counter() - mark) * 1000, 1))
    return {"runs_ms": result, "median_ms": statistics.median(result), "max_ms": max(result)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--sizes", type=int, nargs="+", default=[10000, 100000])
    parser.add_argument("--copy-mib", type=int, default=0)
    parser.add_argument("--sparse-gib", type=int, default=0)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=options.scratch) as temporary:
        path = Path(temporary)
        root = path / "root"
        root.mkdir(mode=0o700)
        with FileManager(root, state=path / "state") as manager:
            results = {}
            for size in options.sizes:
                directory = root / str(size)
                directory.mkdir()
                for index in range(size):
                    (directory / f"entry-{index:08}.txt").touch()
                results[str(size)] = {
                    "full_list": durations(lambda: manager.list(f"/{size}"), 4),
                    "single_name_search": durations(
                        lambda: manager.search(f"/{size}", f"{size - 1:08}", recursive=False), 5),
                }

            if options.copy_mib:
                with (root / "large").open("wb") as stream:
                    chunk = b"Iommu" * 209715 + b"\n"
                    for _ in range(options.copy_mib):
                        stream.write(chunk)
                results["copy_mib"] = {"mib": options.copy_mib,
                                       "verified": durations(lambda: manager.copy("/large", "/copy"), 1)}
                assert manager.checksum("/copy") == manager.checksum("/large")
            if options.sparse_gib:
                with (root / "sparse").open("wb") as stream:
                    stream.seek(options.sparse_gib * 1024 ** 3)
                    stream.write(b"UniFA")
                results["sparse_gib"] = {"gib": options.sparse_gib,
                                         "verified": durations(lambda: manager.copy("/sparse", "/sparse-copy"), 1),
                                         "allocated_bytes": (root / "sparse-copy").stat().st_blocks * 512}
            results["peak_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
