"""A stranger's first run: no accounts file, an empty temporary HOME.

Starts the real command in a child process, makes a real request to its
local port, then stops it. Nothing is left running.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tests  # noqa: E402,F401 hermetic bootstrap; see tests/__init__.py

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def fetch(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8")


class FirstRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "empty-home")
        os.makedirs(self.home)
        self.port = free_port()
        self.env = {key: value for key, value in os.environ.items()
                    if key not in ("HEADROOM_DIR", "CLAUDE_CONFIG_DIR",
                                   "CODEX_HOME")}
        self.env.update({"HOME": self.home, "USERPROFILE": self.home,
                         "HEADROOM_PORT": str(self.port),
                         "PYTHONUNBUFFERED": "1", "PATH": os.defpath})

    def start(self, *args):
        proc = subprocess.Popen(
            [sys.executable, "-m", "headroom", *args], cwd=REPO,
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True)

        def stop():
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            for stream in (proc.stdout, proc.stderr):
                stream.close()

        self.addCleanup(stop)
        base = f"http://127.0.0.1:{self.port}"
        deadline = time.time() + 15
        while time.time() < deadline:
            if proc.poll() is not None:
                self.fail("headroom exited early: " + proc.stderr.read())
            try:
                status, body = fetch(base + "/")
                return proc, base, status, body
            except (urllib.error.URLError, ConnectionError, OSError):
                time.sleep(0.1)
        self.fail("headroom never answered on its port")

    def assert_first_use(self, status, body):
        self.assertEqual(status, 200)
        self.assertIn("No accounts are listed yet", body)
        self.assertIn("headroom connect", body)
        self.assertIn("headroom statusline", body)

    def test_bare_headroom_shows_the_first_use_page(self):
        proc, base, status, body = self.start()
        self.assert_first_use(status, body)
        status, body = fetch(base + "/usage.json")
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(body)["error"], "no accounts listed yet")
        self.assertEqual(fetch(base + "/widget.txt")[0], 503)
        self.assertIsNone(proc.poll())

    def test_serve_shows_the_first_use_page(self):
        proc, base, status, body = self.start("serve")
        self.assert_first_use(status, body)
        self.assertFalse(os.path.exists(
            os.path.join(self.home, ".headroom", "config.json")))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude")))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".codex")))

    def test_serve_demo_opens_with_sample_data(self):
        proc, base, status, body = self.start("serve", "--demo")
        self.assertEqual(status, 200)
        self.assertIn("headroom (demo)", body)
        status, body = fetch(base + "/usage.json")
        self.assertEqual(status, 200)
        names = [row["name"] for row in json.loads(body)["accounts"]]
        self.assertIn("personal", names)
        self.assertEqual(fetch(base + "/widget.json")[0], 200)


if __name__ == "__main__":
    unittest.main()
