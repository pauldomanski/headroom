"""The collector: Claude from status line records, Codex from its app-server.

Every home here is invented inside a temporary folder.
"""
import ast
import builtins
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tests  # noqa: E402,F401 hermetic bootstrap; see tests/__init__.py

from headroom import collect, readings  # noqa: E402

PACKAGE_DIR = os.path.dirname(os.path.abspath(collect.__file__))


def write_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        json.dump(value, handle)


def status_payload(five, seven=None):
    limits = {"five_hour": {"used_percentage": five[0],
                            "resets_at": five[1]}}
    if seven:
        limits["seven_day"] = {"used_percentage": seven[0],
                               "resets_at": seven[1]}
    return {"rate_limits": limits}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.user_home = os.path.join(self.root, "user")
        os.makedirs(self.user_home)
        patcher = mock.patch.dict(os.environ, {
            "HEADROOM_DIR": os.path.join(self.root, "hr"),
            "HOME": self.user_home})
        patcher.start()
        self.addCleanup(patcher.stop)

    def home(self, name):
        path = os.path.join(self.root, "homes", name)
        os.makedirs(path, exist_ok=True)
        return path

    def record(self, home, payload, at):
        readings.write_reading(payload, {"CLAUDE_CONFIG_DIR": home}, at)


class ClaudeRows(Base):
    def account(self, home, name="work"):
        return {"id": "a" * 12, "name": name, "provider": "claude",
                "home": home}

    def test_no_record_says_what_to_do(self):
        row = collect.collect([self.account(self.home("w"))])["accounts"][0]
        self.assertFalse(row["ok"])
        self.assertEqual(row["error_code"], "no_reading_yet")
        self.assertIn("headroom statusline", row["note"])
        self.assertIn("use Claude Code once", row["note"])
        self.assertNotIn("windows", row)

    def test_a_missing_folder_says_so(self):
        row = collect.collect([self.account(
            os.path.join(self.root, "nowhere"))])["accounts"][0]
        self.assertFalse(row["ok"])
        self.assertEqual(row["error_code"], "home_missing")

    def test_a_fresh_record_is_the_reading(self):
        home = self.home("w")
        now = int(time.time())
        self.record(home, status_payload((30, now + 3600),
                                         (60, now + 86400)), now - 5)
        row = collect.collect([self.account(home)])["accounts"][0]
        self.assertTrue(row["ok"])
        self.assertFalse(row["stale"])
        self.assertEqual(row["captured_at"], now - 5)
        self.assertEqual(row["source"], "claude_statusline")
        self.assertEqual(row["windows"]["5h"]["used_percent"], 30.0)
        self.assertEqual(row["windows"]["7d"]["resets_at"], now + 86400)

    def test_an_old_record_keeps_its_value_and_its_age(self):
        home = self.home("w")
        now = int(time.time())
        old = now - collect.OBSERVATION_MAX_AGE - 600
        self.record(home, status_payload((30, now + 3600)), old)
        row = collect.collect([self.account(home)])["accounts"][0]
        self.assertTrue(row["ok"])
        self.assertTrue(row["stale"])
        self.assertEqual(row["captured_at"], old)
        self.assertEqual(row["windows"]["5h"]["used_percent"], 30.0)

    def test_a_window_past_its_reset_is_unknown(self):
        home = self.home("w")
        now = int(time.time())
        self.record(home, status_payload((99, now - 10), (40, now + 86400)),
                    now - 4000)
        row = collect.collect([self.account(home)])["accounts"][0]
        self.assertIsNone(row["windows"]["5h"]["used_percent"])
        self.assertTrue(row["windows"]["5h"]["reset_passed"])
        self.assertEqual(row["windows"]["7d"]["used_percent"], 40.0)
        self.assertEqual(collect.display_left(row["windows"]["5h"]),
                         "unknown")

    def test_email_comes_from_the_settings_file(self):
        home = self.home("w")
        write_json(os.path.join(home, ".claude.json"),
                   {"oauthAccount": {"emailAddress": "sam@example.test"}})
        row = collect.collect([self.account(home)])["accounts"][0]
        self.assertEqual(row["email"], "sam@example.test")
        public = collect.public_snapshot(
            collect.collect([self.account(home)]), redact_emails=True)
        self.assertEqual(public["accounts"][0]["email"], "s***@example.test")

    def test_the_default_home_keeps_its_settings_one_level_up(self):
        home = os.path.join(self.user_home, ".claude")
        os.makedirs(home)
        write_json(os.path.join(self.user_home, ".claude.json"),
                   {"oauthAccount": {"emailAddress": "me@example.test"}})
        self.assertEqual(collect.claude_email(home), "me@example.test")

    def test_without_an_email_the_page_falls_back_to_the_name(self):
        row = collect.collect([self.account(self.home("w"))])["accounts"][0]
        self.assertIsNone(row["email"])

    def test_a_claude_row_opens_only_the_reading_and_the_settings_file(self):
        home = self.home("w")
        now = int(time.time())
        self.record(home, status_payload((30, now + 3600)), now)
        opened = []
        real_open = builtins.open

        def spy(path, *args, **kwargs):
            opened.append(os.path.realpath(str(path)))
            return real_open(path, *args, **kwargs)

        with mock.patch.object(builtins, "open", side_effect=spy), \
                mock.patch.object(subprocess, "Popen",
                                  side_effect=AssertionError("no program")), \
                mock.patch.object(socket, "socket",
                                  side_effect=AssertionError("no network")):
            collect.claude_row(self.account(home), now)
        allowed = {os.path.realpath(readings.reading_path(home)),
                   os.path.realpath(os.path.join(home, ".claude.json"))}
        self.assertTrue(opened)
        self.assertLessEqual(set(opened), allowed)


class CodexRows(Base):
    def account(self, home, name="cx"):
        return {"id": "b" * 12, "name": name, "provider": "codex",
                "home": home}

    def read_result(self, email="cx@example.test"):
        return {"account": {"email": email, "planType": "plus"},
                "rate_limits": {
                    "primary": {"usedPercent": 12, "windowDurationMins": 300,
                                "resetsAt": int(time.time()) + 600},
                    "secondary": {"usedPercent": 40,
                                  "windowDurationMins": 10080}},
                "scoped_limits": {}}

    def test_a_good_answer_is_the_reading(self):
        home = self.home("cx")
        with mock.patch.object(collect, "codex_app_server_read",
                               return_value=self.read_result()) as read:
            row = collect.collect([self.account(home)])["accounts"][0]
        read.assert_called_once_with(home)
        self.assertTrue(row["ok"])
        self.assertEqual(row["email"], "cx@example.test")
        self.assertEqual(row["plan"], "ChatGPT Plus")
        self.assertEqual(row["windows"]["5h"]["used_percent"], 12.0)
        self.assertEqual(row["windows"]["7d"]["used_percent"], 40.0)
        self.assertEqual(row["source"], "codex_app_server")

    def test_an_answer_without_email_leaves_it_empty(self):
        home = self.home("cx")
        with mock.patch.object(collect, "codex_app_server_read",
                               return_value=self.read_result(email=None)):
            row = collect.collect([self.account(home)])["accounts"][0]
        self.assertIsNone(row["email"])

    def test_a_failure_with_no_earlier_reading_says_why(self):
        home = self.home("cx")
        with mock.patch.object(collect, "codex_app_server_read",
                               side_effect=collect.ReadError(
                                   "codex_signed_out")):
            row = collect.collect([self.account(home)])["accounts"][0]
        self.assertFalse(row["ok"])
        self.assertEqual(row["error_code"], "codex_signed_out")
        self.assertIn("codex login", row["note"])

    def test_a_failure_keeps_the_last_reading_with_its_age(self):
        home = self.home("cx")
        with mock.patch.object(collect, "codex_app_server_read",
                               return_value=self.read_result()):
            first = collect.collect([self.account(home)])
        first["accounts"][0]["captured_at"] -= 4000
        with mock.patch.object(collect, "codex_app_server_read",
                               side_effect=collect.ReadError(
                                   "codex_app_server_no_response")):
            row = collect.collect([self.account(home)],
                                  previous=first)["accounts"][0]
        self.assertTrue(row["ok"])
        self.assertTrue(row["stale"])
        self.assertEqual(row["captured_at"],
                         first["accounts"][0]["captured_at"])
        self.assertEqual(row["windows"]["7d"]["used_percent"], 40.0)
        self.assertIn("Could not read Codex just now", row["note"])

    def test_a_kept_reading_past_its_reset_is_unknown(self):
        home = self.home("cx")
        previous = {"accounts": [{
            "name": "cx", "provider": "codex", "ok": True,
            "captured_at": int(time.time()) - 9000,
            "windows": {"5h": {"used_percent": 90,
                               "resets_at": int(time.time()) - 60}}}]}
        with mock.patch.object(collect, "codex_app_server_read",
                               side_effect=collect.ReadError("codex_busy")):
            row = collect.collect([self.account(home)],
                                  previous=previous)["accounts"][0]
        self.assertIsNone(row["windows"]["5h"]["used_percent"])

    def test_error_classification(self):
        classify = collect.classify_codex_appserver_error
        self.assertEqual(classify({"message": "unauthorized"}),
                         "codex_signed_out")
        self.assertEqual(classify({"message": "429 too many requests"}),
                         "codex_busy")
        self.assertEqual(classify({"message": "odd"}), "codex_protocol_error")


FAKE_CODEX = textwrap.dedent('''\
    #!{python}
    import json, os, sys
    home = os.environ.get("CODEX_HOME", "")
    with open(os.path.join(home, "seen.json"), "w") as out:
        json.dump({{"argv": sys.argv[1:],
                   "api_key": "OPENAI_API_KEY" in os.environ}}, out)
    for line in sys.stdin:
        msg = json.loads(line)
        if "id" not in msg:
            continue
        if msg["method"] == "initialize":
            result = {{}}
        elif msg["method"] == "account/rateLimits/read":
            result = {{"rateLimits": {{"primary": {{"usedPercent": 25,
                      "windowDurationMins": 10080, "resetsAt": 1900000000}}}}}}
        else:
            result = {{"account": {{"email": "fake@example.test",
                                   "planType": "pro"}}}}
        print(json.dumps({{"jsonrpc": "2.0", "id": msg["id"],
                           "result": result}}), flush=True)
''')


@unittest.skipIf(os.name == "nt", "the fake codex is a POSIX script")
class CodexAppServer(Base):
    def fake_codex(self):
        path = os.path.join(self.root, "bin", "codex")
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as handle:
            handle.write(FAKE_CODEX.format(python=sys.executable))
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        return path

    def test_it_asks_codex_once_and_reads_the_answer(self):
        home = self.home("cx")
        fake = self.fake_codex()
        started = []
        real_popen = subprocess.Popen

        def spy(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            started.append(proc)
            return proc

        with mock.patch.dict(os.environ, {"HEADROOM_CODEX_BIN": fake,
                                          "OPENAI_API_KEY": "not-used"}), \
                mock.patch.object(collect.subprocess, "Popen",
                                  side_effect=spy):
            read = collect.codex_app_server_read(home, timeout=10)
        self.assertEqual(read["account"]["email"], "fake@example.test")
        self.assertEqual(read["rate_limits"]["primary"]["usedPercent"], 25)
        self.assertEqual(len(started), 1)
        self.assertIsNotNone(started[0].poll(), "codex was left running")
        with open(os.path.join(home, "seen.json")) as handle:
            seen = json.load(handle)
        self.assertEqual(seen["argv"], ["app-server"])
        self.assertFalse(seen["api_key"])

    def test_a_missing_program_is_reported(self):
        with mock.patch.dict(os.environ, {"HEADROOM_CODEX_BIN": ""}), \
                mock.patch.object(collect.shutil, "which", return_value=None):
            with self.assertRaises(collect.ReadError) as caught:
                collect.codex_app_server_read(self.home("cx"))
        self.assertEqual(caught.exception.code, "codex_cli_missing")


class StatusTable(Base):
    def test_status_prints_what_is_left_and_no_chosen_account(self):
        now = 1_800_000_000
        snapshot = {"accounts": [
            {"name": "work", "provider": "claude", "ok": True,
             "captured_at": now - 120,
             "windows": {"5h": {"used_percent": 30, "resets_at": now + 3600},
                         "7d": {"used_percent": 99, "resets_at": now - 1}}},
            {"name": "cx", "provider": "codex", "ok": False,
             "note": "Codex said no"}]}
        rows = collect.status_rows(snapshot, now)
        self.assertEqual(rows[0][:7], ["work", "claude", "70% left",
                                       "in 1h 00m", "unknown", "passed",
                                       "2m"])
        self.assertEqual(rows[1][-1], "Codex said no")


class SourceGuards(unittest.TestCase):
    """What the package may start and where it may connect, read from source."""

    def modules(self):
        for name in sorted(os.listdir(PACKAGE_DIR)):
            if name.endswith(".py"):
                with open(os.path.join(PACKAGE_DIR, name),
                          encoding="utf-8") as handle:
                    yield name, ast.parse(handle.read())

    def imported(self, tree):
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module)
        return names

    def test_only_the_collector_starts_a_program(self):
        users = [name for name, tree in self.modules()
                 if "subprocess" in self.imported(tree)]
        self.assertEqual(users, ["collect.py"])
        tree = dict(self.modules())["collect.py"]
        calls = [node for node in ast.walk(tree)
                 if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Attribute)
                 and isinstance(node.func.value, ast.Name)
                 and node.func.value.id == "subprocess"
                 and node.func.attr in ("Popen", "run", "call",
                                        "check_call", "check_output")]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].func.attr, "Popen")
        self.assertEqual(ast.unparse(calls[0].args[0]),
                         "[binary, 'app-server']")

    def test_nothing_imports_a_network_client(self):
        for name, tree in self.modules():
            banned = self.imported(tree) & {
                "urllib.request", "http.client", "socket", "ssl",
                "ftplib", "smtplib"}
            self.assertEqual(banned, set(), name)


if __name__ == "__main__":
    unittest.main()
