"""Standalone UniFA entry points."""

import argparse
import json
import os
from pathlib import Path
import sys
import zipfile

from . import DISPLAY_VERSION
from .api import METHODS, call, dispatch
from .core import catalog
from .files import FileManager


def parser():
    command = argparse.ArgumentParser(prog="unifa")
    command.add_argument("--version", action="version", version=DISPLAY_VERSION)
    command.add_argument("--root", type=Path, default=Path(os.environ.get("UNIFA_ROOT", Path.home())))
    command.add_argument("--state", type=Path, default=os.environ.get("UNIFA_STATE"))
    command.add_argument("--read-only", action="store_true")
    actions = command.add_subparsers(dest="command", required=True)
    actions.add_parser("catalog")
    actions.add_parser("serve")
    migration = actions.add_parser("integration", help="remove optional legacy registration")
    migration.add_argument("action", choices=["disable"])
    gui = actions.add_parser("gui")
    gui.add_argument("files", nargs="*")
    reserve = actions.add_parser("reserve")
    reserve.add_argument("--graphical", action="store_true")
    reserve.add_argument("--export-root", type=Path)
    inspect = actions.add_parser("inspect")
    inspect.add_argument("file")
    for action in ("op", "request"):
        operation = actions.add_parser(action)
        operation.add_argument("method", choices=sorted(METHODS))
        operation.add_argument("params", nargs="?", default="{}")
    return command


def main(argv=None):
    arguments = parser().parse_args(argv)
    try:
        if arguments.command == "catalog":
            result = catalog()
        elif arguments.command == "integration":
            from .integration import disable
            result = disable()
        elif arguments.command == "request":
            result = call(arguments.method, json.loads(arguments.params))
        else:
            with FileManager(arguments.root, state=arguments.state, read_only=arguments.read_only) as manager:
                if arguments.command == "gui":
                    from .browser import main as gui_main
                    return gui_main(manager, arguments.files)
                if arguments.command == "serve":
                    from .service import serve
                    serve(manager)
                    return 0
                if arguments.command == "reserve":
                    from .reserve import main as reserve_main
                    return reserve_main(manager, arguments.graphical, arguments.export_root)
                if arguments.command == "inspect":
                    from .service import legacy_inspect
                    result = legacy_inspect(manager, {"path": os.path.abspath(arguments.file)})
                else:
                    result = dispatch(manager, arguments.method, json.loads(arguments.params))
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, RuntimeError, ImportError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
