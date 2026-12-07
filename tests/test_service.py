import json
import os
from pathlib import Path

from unifa.api import call, RemoteError
import socket
import subprocess
import sys
import tempfile
import time
import unittest


class ServiceTests(unittest.TestCase):
    def test_api_and_recovery_after_crash(self):
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as temporary:
            runtime = Path(temporary)
            profile = runtime / "profile"
            profile.mkdir(mode=0o700)
            target = profile / "fixture.txt"
            target.write_bytes((root / "LICENSE").read_bytes())
            environment = dict(os.environ, XDG_RUNTIME_DIR=str(runtime),
                               UNIFA_ROOT=str(profile), UNIFA_STATE=str(runtime / "state"))

            def start():
                process = subprocess.Popen([sys.executable, "-m", "unifa", "serve"],
                                           cwd=root, env=environment,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                for attempt in range(100):
                    if process.poll() is not None:
                        self.fail(process.stderr.read().decode())
                    try:
                        with socket.socket(socket.AF_UNIX) as connection:
                            connection.connect(str(runtime / "unifa.sock"))
                        return process
                    except OSError:
                        time.sleep(.02)
                process.terminate()
                process.wait(timeout=5)
                self.fail("Service did not become ready")

            def request(operation):
                with socket.socket(socket.AF_UNIX) as connection:
                    connection.settimeout(15)
                    connection.connect(str(runtime / "unifa.sock"))
                    payload = {"operation": operation, "path": str(target)}
                    connection.sendall(json.dumps(payload).encode() + b"\n")
                    with connection.makefile("rb") as stream:
                        return json.loads(stream.readline())

            process = start()
            try:
                self.assertEqual(request("inspect")["result"]["content"], "utf-8")
                self.assertFalse(request("run")["ok"])
                address = runtime / "unifa.sock"
                self.assertEqual(address.stat().st_mode & 0o777, 0o600)
                self.assertEqual(call("hello", address=address)["version"], 1)
                self.assertEqual(call("list", {"path": "/", "limit": 1}, address=address)["total"], 1)
                self.assertEqual(call("create", {"target": "/new"}, address=address)["kind"], "file")
                with self.assertRaisesRegex(RemoteError, "invalid_request"):
                    call("stat", {"path": "/", "role": "operator"}, address=address)
                with self.assertRaisesRegex(RemoteError, "permission_denied"):
                    call("stat", {"path": "/System/member"}, address=address)
                process.kill()
                process.wait()
                process.stderr.close()
                process = start()
                self.assertTrue(request("inspect")["ok"])
            finally:
                process.terminate()
                process.wait(timeout=5)
                process.stderr.close()
            self.assertFalse((runtime / "unifa.sock").exists())
