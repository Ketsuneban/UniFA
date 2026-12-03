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
    commands.add_parser("serve")
    gui = commands.add_parser("gui")
    gui.add_argument("files", nargs="*")
    integration = commands.add_parser("integration")
    integration.add_argument("action", choices=["enable", "disable"])
    inspect = commands.add_parser("inspect")
    inspect.add_argument("file")
    importer = commands.add_parser("import")
    importer.add_argument("source")
    importer.add_argument("destination")
    importer.add_argument("--category", required=True, choices=catalog())
    arguments = parser.parse_args()
    if arguments.command == "gui":
        from .gui import main as gui_main
        return gui_main(arguments.files)
    try:
        if arguments.command == "serve":
            from .service import serve
            serve()
            return 0
        elif arguments.command == "integration":
            from .integration import enable, disable
            result = enable() if arguments.action == "enable" else disable()
        elif arguments.command == "catalog":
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
