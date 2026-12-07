"""Listing an account: a name, a provider and an existing config home.

Every home here is invented inside a temporary folder.
"""
import io
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tests  # noqa: E402,F401 hermetic bootstrap; see tests/__init__.py

from headroom import __main__, connect, paths, registry, wizard  # noqa: E402


def tree(root):
    found = []
    for directory, _, files in os.walk(root):
        found.extend(os.path.join(directory, name) for name in files)
    return sorted(found)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.user = os.path.join(self.root, "user")
        os.makedirs(self.user)
        patcher = mock.patch.dict(os.environ, {
            "HEADROOM_DIR": os.path.join(self.root, "hr"),
            "HOME": self.user})
        patcher.start()
        self.addCleanup(patcher.stop)

    def home(self, name):
        path = os.path.join(self.root, "homes", name)
        os.makedirs(path, exist_ok=True)
        with open(os.path.join(path, "settings.json"), "w") as handle:
            handle.write("{}")
        return path

    def run_cli(self, *args, stdin=()):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("builtins.input", side_effect=list(stdin)), \
                redirect_stdout(out), redirect_stderr(err):
            code = __main__.main(list(args))
        return code, out.getvalue(), err.getvalue()


class ConnectCommand(Base):
    def test_it_records_the_account_and_touches_nothing_in_the_home(self):
        home = self.home("work")
        before = tree(home)
        code, out, _ = self.run_cli("connect", "work", "--provider",
                                    "claude", "--home", home)
        self.assertEqual(code, 0)
        self.assertEqual(tree(home), before)
        accounts = registry.accounts()
        self.assertEqual([(a["name"], a["provider"], a["home"])
                          for a in accounts],
                         [("work", "claude", os.path.realpath(home))])
        self.assertRegex(accounts[0]["id"], r"^[0-9a-f]{12,32}$")
        self.assertIn('"command": "headroom statusline"', out)
        self.assertIn(os.path.join(os.path.realpath(home), "settings.json"),
                      out)

    def test_a_missing_folder_is_refused(self):
        code, _, err = self.run_cli(
            "connect", "work", "--provider", "codex", "--home",
            os.path.join(self.root, "nope"))
        self.assertEqual(code, 1)
        self.assertIn("folder not found", err)
        self.assertFalse(os.path.exists(paths.config_path()))

    def test_one_folder_cannot_be_listed_twice(self):
        home = self.home("work")
        self.run_cli("connect", "a", "--provider", "claude", "--home", home)
        code, _, err = self.run_cli("connect", "b", "--provider", "claude",
                                    "--home", home)
        self.assertEqual(code, 1)
        self.assertIn("already listed", err)
        self.assertEqual([a["name"] for a in registry.accounts()], ["a"])

    def test_bad_names_and_flags_are_refused(self):
        home = self.home("work")
        self.assertEqual(self.run_cli("connect", "Bad Name", "--provider",
                                      "claude", "--home", home)[0], 1)
        self.assertEqual(self.run_cli("connect", "x", "--adopt", home)[0], 2)

    def test_prompts_fill_in_what_was_not_given(self):
        home = self.home("cx")
        code, _, _ = self.run_cli("connect", stdin=["2", "", home])
        self.assertEqual(code, 0)
        account = registry.accounts()[0]
        self.assertEqual((account["name"], account["provider"]),
                         ("codex", "codex"))

    def test_the_default_home_is_offered(self):
        os.makedirs(os.path.join(self.user, ".claude"))
        self.assertEqual(connect.default_home("claude", {}),
                         os.path.join(self.user, ".claude"))
        self.assertEqual(connect.default_home(
            "codex", {"CODEX_HOME": "/x/codex"}), "/x/codex")
        found = connect.detect_existing()
        self.assertEqual([item["provider"] for item in found], ["claude"])


class Wizard(Base):
    def test_setup_lists_an_account_and_builds_the_dashboard(self):
        home = os.path.join(self.user, ".claude")
        os.makedirs(home)
        answers = [
            "y",          # list the found claude home
            "",           # name: claude
            "n",          # no more accounts
            "",           # theme: default
            "My usage",   # title
            "",           # redact: yes
            "",           # port: default
        ]
        with mock.patch.object(wizard.collector, "run_collect") as collected:
            code, out, _ = self.run_cli("setup", stdin=answers)
        self.assertEqual(code, 0)
        collected.assert_called_once()
        config = registry.load()
        self.assertEqual(config["dashboard"]["title"], "My usage")
        self.assertEqual(config["accounts"][0]["name"], "claude")
        self.assertNotIn("routing", config)
        self.assertTrue(os.path.exists(
            os.path.join(paths.public_dir(), "index.html")))
        self.assertIn("headroom statusline", out)
        self.assertEqual(os.listdir(home), [])


class HelpMatchesCommands(unittest.TestCase):
    def test_every_command_in_the_help_exists(self):
        commands = re.findall(r"^  headroom ([a-z][a-z-]*)",
                              __main__.__doc__, re.MULTILINE)
        self.assertIn("status", commands)
        with open(__main__.__file__, encoding="utf-8") as handle:
            source = handle.read()
        for command in commands:
            self.assertTrue(f'"{command}"' in source, command)
        for gone in ("pick", "env", "rotate", "handoff", "run", "claude",
                     "codex", "launch", "supervise", "reserve", "ps",
                     "ops-status", "fable", "mark", "clear", "repin", "caps"):
            self.assertNotIn(gone, commands)
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                self.assertEqual(__main__.main([gone]), 2, gone)


if __name__ == "__main__":
    unittest.main()
