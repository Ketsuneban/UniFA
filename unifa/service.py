"""Idle user service exposing a bounded, local file-inspection API."""

import json
import fcntl
import os
from pathlib import Path
import signal
import socket
import stat
import subprocess
import sys

MAX_REQUEST = 8192


def socket_path():
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime:
        raise RuntimeError("XDG_RUNTIME_DIR не задан")
    root = Path(runtime)
    info = root.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise RuntimeError("Небезопасный каталог сеанса")
    return root / "unifa.sock"


def inspect_request(request):
    if not isinstance(request, dict) or request.get("operation") != "inspect":
        raise ValueError("Поддерживается операция inspect")
    path = request.get("path")
    if not isinstance(path, str) or not Path(path).is_absolute():
        raise ValueError("Требуется абсолютный путь")
    # Parsing runs in a child so a timeout or decoder failure leaves the service
    # available. No content from the inspected file is executed.
    result = subprocess.run([sys.executable, "-m", "unifa", "inspect", path],
                            capture_output=True, timeout=10,
                            cwd=Path(__file__).resolve().parent.parent)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace")[:2000])
    return json.loads(result.stdout)


def serve():
    path = socket_path()
    lock_fd = os.open(path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if path.exists() or path.is_symlink():
            previous = path.lstat()
            if not stat.S_ISSOCK(previous.st_mode) or previous.st_uid != os.getuid():
                raise RuntimeError("Путь службы занят посторонним объектом")
            path.unlink()
    except Exception:
        os.close(lock_fd)
        raise
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        # A failed bind preserves an existing service's socket.
        listener.bind(str(path))
    except Exception:
        listener.close()
        os.close(lock_fd)
        raise
    os.chmod(path, 0o600)
    listener.listen(4)

    def stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        while True:
            connection, address = listener.accept()
            with connection:
                connection.settimeout(2)
                try:
                    with connection.makefile("rb") as stream:
                        line = stream.readline(MAX_REQUEST + 1)
                    if len(line) > MAX_REQUEST or not line.endswith(b"\n"):
                        raise ValueError("Слишком большой или незавершённый запрос")
                    response = {"ok": True, "result": inspect_request(json.loads(line))}
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    response = {"ok": False, "error": str(error)}
                try:
                    connection.sendall(json.dumps(response, ensure_ascii=False).encode() + b"\n")
                except OSError:
                    pass
    except KeyboardInterrupt:
        pass
    finally:
        listener.close()
        path.unlink(missing_ok=True)
        os.close(lock_fd)
