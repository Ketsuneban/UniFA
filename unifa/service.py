"""Private, per-user Unix socket for the standalone file service."""

from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
import signal
import socket
import stat
import struct
import threading
import zipfile

from .api import MAX_REQUEST, MAX_RESPONSE, VERSION, dispatch, error_code, socket_path
from .core import inspect_file
from .formats import archive_entries, file_stream, MAX_ARCHIVE


def legacy_inspect(manager, request):
    path = request.get("path")
    if not isinstance(path, str) or not os.path.isabs(path):
        raise ValueError("Требуется абсолютный путь")
    logical = manager.root.logical(path)
    with file_stream(manager.root, logical) as (stream, name, size):
        if stream.read(4) in (b"PK\x03\x04", b"PK\x05\x06"):
            if size > MAX_ARCHIVE:
                raise ValueError("Архив превышает лимит API")
            archive_entries(stream, size)
        result = inspect_file(f"/proc/self/fd/{stream.fileno()}")
        result.update(name=name, extension=os.path.splitext(name)[1])
        return result


def reply(manager, request):
    if not isinstance(request, dict):
        raise ValueError("Ожидается JSON-объект")
    if "version" not in request and request.get("operation") == "inspect":
        return {"ok": True, "result": legacy_inspect(manager, request)}
    request_id = request.get("id")
    if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
        raise ValueError("Некорректный ID")
    envelope = {"version": VERSION, "id": request_id}
    if type(request.get("version")) is not int or request["version"] != VERSION:
        return envelope | {"ok": False, "code": "incompatible_version"}
    try:
        if set(request) != {"version", "id", "method", "params"}:
            raise ValueError("Некорректный конверт")
        result = dispatch(manager, request["method"], request["params"])
        return envelope | {"ok": True, "result": result}
    except (OSError, ValueError, TypeError, RuntimeError, zipfile.BadZipFile) as error:
        return envelope | {"ok": False, "code": error_code(error)}


def handle(manager, connection):
    with connection:
        connection.settimeout(2)
        credentials = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        _, uid, _ = struct.unpack("3i", credentials)
        if uid != os.getuid():
            return
        try:
            with connection.makefile("rb") as stream:
                line = stream.readline(MAX_REQUEST + 1)
            if not line:
                return
            if len(line) > MAX_REQUEST or not line.endswith(b"\n"):
                raise ValueError("Некорректная длина запроса")
            response = reply(manager, json.loads(line))
        except (OSError, ValueError, TypeError, RuntimeError, zipfile.BadZipFile) as error:
            response = {"ok": False, "version": VERSION, "id": None, "code": error_code(error)}
        encoded = json.dumps(response).encode() + b"\n"
        if len(encoded) > MAX_RESPONSE:
            encoded = json.dumps({"ok": False, "version": VERSION, "id": response.get("id"),
                                  "code": "response_too_large"}).encode() + b"\n"
        try:
            connection.sendall(encoded)
        except OSError:
            pass


def serve(manager):
    path = socket_path()
    lock = os.open(path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    bound = False
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            previous = path.lstat()
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISSOCK(previous.st_mode) or previous.st_uid != os.getuid():
                raise RuntimeError("Путь сокета занят")
            path.unlink()
        old_mask = os.umask(0o177)
        try:
            listener.bind(str(path))
            bound = True
        finally:
            os.umask(old_mask)
        listener.listen(8)
        listener.settimeout(.25)
        stopping = threading.Event()
        previous_handler = signal.signal(signal.SIGTERM, lambda *_: stopping.set())
        slots = threading.BoundedSemaphore(4)

        def worker(connection):
            try:
                handle(manager, connection)
            finally:
                slots.release()

        try:
            with ThreadPoolExecutor(max_workers=4) as pool:
                while not stopping.is_set():
                    try:
                        connection, _ = listener.accept()
                    except TimeoutError:
                        continue
                    if slots.acquire(blocking=False):
                        pool.submit(worker, connection)
                    else:
                        connection.close()
        finally:
            signal.signal(signal.SIGTERM, previous_handler)
    except KeyboardInterrupt:
        pass
    finally:
        listener.close()
        if bound:
            path.unlink(missing_ok=True)
        os.close(lock)
