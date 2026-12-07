"""Transport-neutral version 1 protocol and bounded Unix-socket client."""

import errno
import json
import os
from pathlib import Path
import socket
import stat
import zipfile

from . import formats
from .files import Cancelled

VERSION = 1
MAX_REQUEST = 16384
MAX_RESPONSE = 4 * 1024 * 1024
METHODS = {
    "list": ({"path"}, {"offset", "limit", "sort", "hidden"}),
    "pack_zip": ({"paths", "target"}, set()),
    "extract_zip": ({"source", "target"}, set()),
    "plan_rename": ({"directory", "mappings"}, set()),
    "rename_batch": ({"directory", "mappings"}, set()),
    "get_job_plan": ({"job"}, set()),
    "clear_recent": (set(), set()),
    "compare": ({"left", "right"}, {"verify", "limit"}),
    "stat": ({"path"}, set()), "search": ({"path"}, {"query", "recursive", "limit", "filters"}),
    "create": ({"target"}, {"directory"}), "copy": ({"source", "target"}, {"conflict"}),
    "move": ({"source", "target"}, set()), "trash": ({"path"}, set()),
    "trash_items": (set(), set()), "restore": ({"item"}, {"target"}),
    "jobs": (set(), set()), "settings": (set(), set()), "set_setting": ({"key", "value"}, set()),
    "metadata": ({"path"}, set()), "set_metadata": ({"path", "tags", "color", "favorite"}, set()),
    "saved_locations": ({"source"}, set()), "save_workspace": ({"name", "paths"}, set()),
    "workspaces": (set(), set()), "checksum": ({"path"}, set()),
    "inspect": ({"path"}, set()), "preview_text": ({"path"}, set()),
    "intake": ({"source"}, set()), "hello": (set(), set()),
}


def socket_path():
    value = os.environ.get("XDG_RUNTIME_DIR")
    if not value:
        raise RuntimeError("XDG_RUNTIME_DIR не задан")
    root = Path(value)
    info = root.lstat()
    if not root.is_absolute() or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RuntimeError("Небезопасный каталог сеанса")
    return root / "unifa.sock"


def checked_arguments(method, params):
    required, optional = METHODS[method]
    if not isinstance(params, dict) or not required <= params.keys() <= required | optional:
        raise ValueError("Недопустимые параметры метода")
    booleans = {"recursive", "hidden", "favorite", "verify"}
    if method == "create":
        booleans.add("directory")
    numbers = {"offset", "limit"}
    for key, value in params.items():
        if key in {"value", "mappings", "filters"}:
            continue
        if key in booleans:
            if type(value) is not bool:
                raise ValueError("Ожидается логическое значение")
        elif key in numbers:
            if type(value) is not int:
                raise ValueError("Ожидается целое число")
        elif key in {"tags", "paths"}:
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise ValueError("Ожидается список строк")
        elif not isinstance(value, str) or len(value) > 4096:
            raise ValueError("Ожидается ограниченная строка")


def dispatch(manager, method, params):
    if not isinstance(method, str) or method not in METHODS:
        raise NotImplementedError("Метод недоступен")
    checked_arguments(method, params)
    if method == "hello":
        return {"version": VERSION, "profile": "standalone",
                "read_only": manager.root.read_only, "intake_policy": "unavailable",
                "methods": sorted(METHODS), "root": "/"}
    if method == "list":
        params = dict(params)
        offset, limit = params.pop("offset", 0), params.pop("limit", 300)
        if not 0 <= offset or not 1 <= limit <= 1000:
            raise ValueError("Недопустимая страница")
        entries = manager.list(**params)
        return {"items": entries[offset:offset + limit], "total": len(entries),
                "next_offset": offset + limit if offset + limit < len(entries) else None}
    if method == "stat":
        return manager.root.stat(**params)
    if method in {"inspect", "preview_text"}:
        return getattr(formats, method)(manager.root, **params)
    if method == "intake":
        manager.writable()
        return formats.hold_external(manager.root, **params)
    if method == "jobs":
        return list(manager.jobs())
    return getattr(manager, method)(**params)


def error_code(error):
    if isinstance(error, PermissionError):
        return "permission_denied"
    if isinstance(error, FileExistsError):
        return "conflict"
    if isinstance(error, FileNotFoundError):
        return "not_found"
    if isinstance(error, Cancelled):
        return "cancelled"
    if isinstance(error, zipfile.BadZipFile):
        return "unsafe_format"
    if isinstance(error, NotImplementedError):
        return "unsupported"
    if isinstance(error, (ValueError, TypeError, UnicodeError)):
        return "invalid_request"
    if isinstance(error, OSError):
        return {errno.EACCES: "permission_denied", errno.EPERM: "permission_denied",
                errno.ENOENT: "not_found", errno.EEXIST: "conflict", errno.EROFS: "read_only",
                errno.ENOSPC: "no_space", errno.ESTALE: "changed_source",
                errno.ETIMEDOUT: "timeout"}.get(error.errno, "io_error")
    return "internal_error"


class RemoteError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def call(method, params=None, *, address=None, request_id="cli"):
    request = json.dumps({"version": VERSION, "id": request_id, "method": method,
                          "params": params or {}}).encode() + b"\n"
    if len(request) > MAX_REQUEST:
        raise ValueError("Запрос превышает лимит")
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(30)
        connection.connect(str(address or socket_path()))
        connection.sendall(request)
        with connection.makefile("rb") as stream:
            response = stream.readline(MAX_RESPONSE + 1)
    if len(response) > MAX_RESPONSE or not response.endswith(b"\n"):
        raise RemoteError("invalid_response")
    result = json.loads(response)
    if result.get("id") != request_id or result.get("version") != VERSION:
        raise RemoteError("invalid_response")
    if not result.get("ok"):
        raise RemoteError(result["code"])
    return result["result"]
