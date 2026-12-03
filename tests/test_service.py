import json
import os
from pathlib import Path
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
            environment = dict(os.environ, XDG_RUNTIME_DIR=str(runtime))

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
                    payload = {"operation": operation, "path": str(root / "LICENSE")}
                    connection.sendall(json.dumps(payload).encode() + b"\n")
                    with connection.makefile("rb") as stream:
                        return json.loads(stream.readline())

            process = start()
            try:
                self.assertEqual(request("inspect")["result"]["content"], "utf-8")
                self.assertFalse(request("run")["ok"])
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
