"""Stable command-line entry point for the initial UniFA core."""

import argparse
import json
import sys
import zipfile

from . import DISPLAY_VERSION
from .core import catalog, create_native, inspect_file


def main():
    parser = argparse.ArgumentParser(prog="unifa")
    parser.add_argument("--version", action="version", version=DISPLAY_VERSION)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("catalog")
    inspect = commands.add_parser("inspect")
    inspect.add_argument("file")
    importer = commands.add_parser("import")
    importer.add_argument("source")
    importer.add_argument("destination")
    importer.add_argument("--category", required=True, choices=catalog())
    arguments = parser.parse_args()
    try:
        if arguments.command == "catalog":
            result = catalog()
        elif arguments.command == "inspect":
            result = inspect_file(arguments.file)
        else:
            result = create_native(arguments.source, arguments.destination, arguments.category)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
