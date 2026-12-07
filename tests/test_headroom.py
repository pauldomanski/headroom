"""headroom test suite — stdlib unittest only, no network.

Run:  python3 -m unittest discover -s tests   (from the repo root)

Covers locks, private file modes, config validation and old configs,
redaction, timestamps, the public snapshot projection, Codex window
mapping, collection locking and account removal.
"""
import ast
import errno
import importlib
import json
import hashlib
import io
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tests  # noqa: E402,F401 hermetic bootstrap; see tests/__init__.py

from headroom import (  # noqa: E402
    __main__, collect, connect, dashboard, history, paths,
    registry, locks, tokens,
)


def _slot_id(name):
    return hashlib.sha256(name.encode()).hexdigest()[:12]


def _claude_row(name="a", used5h=10.0, used7d=20.0, ok=True, **over):
    now = int(time.time())
    row = {
        "id": _slot_id(name), "name": name, "provider": "claude",
        "ok": ok, "stale": False, "captured_at": now - 10,
        "source": "claude_statusline",
        "windows": {
            "5h": {"used_percent": used5h, "resets_at": now + 3600,
                   "window_minutes": 300},
            "7d": {"used_percent": used7d, "resets_at": now + 8 * 86400,
                   "window_minutes": 10080},
        },
    }
    row.update(over)
    return row


def _account(name="a", provider="claude"):
    return {"name": name, "provider": provider, "home": "/tmp/hr-t/" + name}


class LockAbstraction(unittest.TestCase):
    def test_unix_backend_is_a_direct_flock_passthrough(self):
        backend = mock.Mock(LOCK_EX=2, LOCK_NB=4, LOCK_SH=1, LOCK_UN=8)
        handle = object()
        with mock.patch.object(locks, "_msvcrt", None), \
                mock.patch.object(locks, "_fcntl", backend):
            self.assertTrue(locks.exclusive(handle, blocking=False))
            self.assertTrue(locks.shared(handle))
            locks.unlock(handle)
        self.assertEqual(backend.flock.call_args_list, [
            mock.call(handle, 6), mock.call(handle, 1), mock.call(handle, 8)])

    def test_windows_backend_locks_byte_zero_and_unlocks_before_close(self):
        class Shim:
            LK_LOCK = 1
            LK_NBLCK = 2
            LK_UNLCK = 3

            def __init__(self):
                self.calls = []

            def locking(self, descriptor, mode, count):
                self.calls.append(
                    (os.lseek(descriptor, 0, os.SEEK_CUR), mode, count))

        shim = Shim()
        with tempfile.TemporaryFile("w+b") as handle, \
                mock.patch.object(locks, "_msvcrt", shim):
            handle.write(b"lock")
            handle.seek(3)
            self.assertTrue(locks.exclusive(handle))
            handle.seek(2)
            locks.unlock(handle)
            descriptor = os.dup(handle.fileno())
            locks.exclusive(descriptor)
            locks.close(descriptor)
        self.assertEqual(shim.calls, [(0, shim.LK_LOCK, 1),
                                      (0, shim.LK_UNLCK, 1),
                                      (0, shim.LK_LOCK, 1),
                                      (0, shim.LK_UNLCK, 1)])

    def test_windows_nonblocking_contention_and_shared_refusal(self):
        backend = mock.Mock(LK_LOCK=1, LK_NBLCK=2, LK_UNLCK=3)
        backend.locking.side_effect = OSError(errno.EACCES, "held")
        with tempfile.TemporaryFile("w+b") as handle, \
                mock.patch.object(locks, "_msvcrt", backend):
            self.assertFalse(locks.exclusive(handle, blocking=False))
            with self.assertRaises(locks.UnsupportedOnWindows):
                locks.shared(handle)

    def test_real_backend_reports_nonblocking_contention(self):
        with tempfile.TemporaryDirectory() as directory:
            lock_path = os.path.join(directory, "real.lock")
            with open(lock_path, "w+b") as first, open(lock_path, "r+b") as second:
                first.write(b"x")
                first.flush()
                locks.exclusive(first)
                try:
                    self.assertFalse(locks.exclusive(second, blocking=False))
                finally:
                    locks.unlock(first)

    def test_permission_helpers_are_noops_on_windows(self):
        with mock.patch.object(paths.os, "name", "nt"), \
                mock.patch.object(paths.os, "chmod") as chmod, \
                mock.patch.object(paths.os, "fchmod", create=True) as fchmod:
            paths.chmod_private("ignored", 0o700)
            paths.fchmod_private(7, 0o600)
        chmod.assert_not_called()
        fchmod.assert_not_called()


class PrivateModes(unittest.TestCase):
    """chmod_private only calls chmod when the mode is wrong."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = os.path.join(self.temp.name, "state")
        os.makedirs(self.directory, mode=0o700)

    def mode(self, path=None):
        return stat.S_IMODE(os.stat(path or self.directory).st_mode)

    def test_an_already_correct_mode_never_calls_chmod(self):
        with mock.patch.object(paths.os, "chmod") as chmod:
            paths.ensure_private(self.directory)
        chmod.assert_not_called()

    # The three tests below assert POSIX chmod semantics; on Windows both
    # helpers are documented no-ops (see test_windows_gets_the_documented_no_op).
    @unittest.skipIf(os.name == "nt", "POSIX modes are not meaningful here")
    def test_a_wrong_mode_is_still_corrected(self):
        os.chmod(self.directory, 0o755)
        paths.ensure_private(self.directory)
        self.assertEqual(self.mode(), 0o700)

    @unittest.skipIf(os.name == "nt", "POSIX modes are not meaningful here")
    def test_a_missing_path_still_raises_from_the_chmod(self):
        with self.assertRaises(FileNotFoundError):
            paths.chmod_private(os.path.join(self.temp.name, "nope"), 0o700)

    @unittest.skipIf(os.name == "nt", "POSIX modes are not meaningful here")
    def test_a_correct_descriptor_mode_never_calls_fchmod(self):
        path = os.path.join(self.temp.name, "f.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{}")
        os.chmod(path, 0o600)
        with open(path, "r", encoding="utf-8") as handle:
            with mock.patch.object(paths.os, "fchmod") as fchmod:
                paths.fchmod_private(handle.fileno(), 0o600)
            fchmod.assert_not_called()
            paths.fchmod_private(handle.fileno(), 0o640)
        self.assertEqual(self.mode(path), 0o640)

    def test_windows_gets_the_documented_no_op(self):
        # On nt both entry points return without reaching _apply_mode;
        # os.fchmod does not exist there. Runs everywhere by pinning os.name.
        with mock.patch.object(paths.os, "name", "nt"), \
                mock.patch.object(paths, "_apply_mode") as apply_mode:
            paths.chmod_private(self.directory, 0o700)
            paths.fchmod_private(3, 0o600)
        apply_mode.assert_not_called()


class PlatformImportCleanliness(unittest.TestCase):
    def test_platform_imports_are_isolated_or_guarded(self):
        package_dir = os.path.dirname(paths.__file__)
        seen_termios = []
        for name in os.listdir(package_dir):
            if not name.endswith(".py"):
                continue
            filename = os.path.join(package_dir, name)
            with open(filename, encoding="utf-8") as handle:
                tree = ast.parse(handle.read(), filename=filename)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported = {alias.name for alias in node.names}
                    if "fcntl" in imported:
                        self.assertEqual(name, "locks.py")
                    if "termios" in imported:
                        seen_termios.append((name, node))
            direct = [node for node in tree.body if isinstance(node, ast.Import)]
            self.assertFalse(any(alias.name in {"fcntl", "termios"}
                                 for node in direct for alias in node.names))
            importlib.import_module("headroom." + name[:-3])
        # nothing in headroom drives a terminal any more
        self.assertEqual([name for name, _ in seen_termios], [])


class RegistryValidation(unittest.TestCase):
    def test_rejects_bad_schema(self):
        with self.assertRaises(registry.RegistryError):
            registry.validate({"accounts": []})

    def test_rejects_bad_name(self):
        cfg = {"schema_version": 1, "accounts": [
            {"name": "Bad Name!", "provider": "claude", "home": "/tmp/x"}]}
        with self.assertRaises(registry.RegistryError):
            registry.validate(cfg)

    def test_rejects_duplicate_home(self):
        cfg = {"schema_version": 1, "accounts": [
            {"name": "a", "provider": "claude", "home": "/tmp/x"},
            {"name": "b", "provider": "claude", "home": "/tmp/x"}]}
        with self.assertRaises(registry.RegistryError):
            registry.validate(cfg)

    def test_accepts_valid(self):
        cfg = {"schema_version": 1, "accounts": [
            {"name": "personal", "provider": "claude", "home": "~/.claude"}]}
        self.assertEqual(registry.validate(cfg), cfg)

    def test_token_extra_roots_reject_bad_labels_providers_and_duplicates(self):
        base = {"schema_version": 1, "accounts": [_account("alpha")]}
        entries = [
            [{"label": "", "provider": "claude", "path": "/tmp"}],
            [{"label": "bad@example", "provider": "claude",
              "path": "/tmp"}],
            [{"label": "x" * 41, "provider": "claude", "path": "/tmp"}],
            [{"label": "interactive", "provider": "other", "path": "/tmp"}],
            [{"label": "alpha", "provider": "claude", "path": "/tmp"}],
            [{"label": "interactive", "provider": "claude", "path": "/tmp"},
             {"label": "interactive", "provider": "codex", "path": "/tmp"}],
        ]
        for roots in entries:
            config = dict(base, dashboard={"token_extra_roots": roots})
            with self.subTest(roots=roots), \
                    self.assertRaises(registry.RegistryError):
                registry.validate(config)

    def test_token_extra_root_bad_paths_are_skipped_and_partial(self):
        with tempfile.TemporaryDirectory() as directory:
            regular_file = os.path.join(directory, "file")
            with open(regular_file, "w", encoding="utf-8") as handle:
                handle.write("x")
            config = {"schema_version": 1, "accounts": [_account("alpha")],
                      "dashboard": {"token_extra_roots": [
                          {"label": "valid", "provider": "claude",
                           "path": directory},
                          {"label": "relative", "provider": "codex",
                           "path": "sessions"},
                          {"label": "missing", "provider": "claude",
                           "path": os.path.join(directory, "missing")},
                          {"label": "file", "provider": "claude",
                           "path": regular_file},
                      ]}}
            self.assertEqual(registry.validate(config), config)
            roots, partial = registry.token_extra_roots(
                config, include_status=True)
        self.assertTrue(partial)
        self.assertEqual([root["name"] for root in roots], ["valid"])

    def test_virtual_slot_id_is_stable_and_outside_registry_namespace(self):
        home = "/tmp/headroom-roots/../primary"
        canonical = registry.expand(home)
        expected = "x-" + hashlib.sha256(
            f"Primary CLI home\0claude\0{canonical}".encode()).hexdigest()[:24]
        slot = registry.virtual_slot_id(
            "Primary CLI home", "claude", home)
        self.assertEqual(slot, expected)
        self.assertEqual(slot, registry.virtual_slot_id(
            "Primary CLI home", "claude", canonical))
        self.assertNotEqual(slot, registry.virtual_slot_id(
            "Primary CLI home", "codex", canonical))
        self.assertNotEqual(slot, registry.virtual_slot_id(
            "Primary CLI home", "claude", "/tmp/another-home"))
        self.assertRegex(slot, registry.VIRTUAL_ID_RE)
        self.assertNotRegex(slot, registry.ID_RE)
        self.assertNotEqual(slot, _slot_id("Primary CLI home"))

    def test_token_extra_roots_reject_derived_id_and_canonical_root_collisions(self):
        base = {"schema_version": 1, "accounts": [_account("alpha")]}
        duplicate_roots = (
            [
                {"label": "one", "provider": "claude", "path": "/tmp/root"},
                {"label": "two", "provider": "codex", "path": "/tmp/./root"},
            ],
            [{"label": "one", "provider": "claude",
              "path": _account("alpha")["home"]}],
        )
        for roots in duplicate_roots:
            config = dict(base, dashboard={"token_extra_roots": roots})
            with self.subTest(roots=roots), \
                    self.assertRaisesRegex(
                        registry.RegistryError, "canonical root"):
                registry.validate(config)

        collision = dict(base, dashboard={"token_extra_roots": [
            {"label": "one", "provider": "claude", "path": "/tmp/one"},
            {"label": "two", "provider": "codex", "path": "/tmp/two"},
        ]})
        with mock.patch.object(
                registry, "virtual_slot_id", return_value="x-" + "a" * 24), \
                self.assertRaisesRegex(registry.RegistryError,
                                       "duplicate derived id"):
            registry.validate(collision)

    def test_rejects_invalid_or_duplicate_slot_ids(self):
        invalid = {"schema_version": 1, "accounts": [
            dict(_account("a"), id="NOT-HEX")]}
        duplicate = {"schema_version": 1, "accounts": [
            dict(_account("a"), id="aaaaaaaaaaaa"),
            dict(_account("b"), id="aaaaaaaaaaaa")]}
        for config in (invalid, duplicate):
            with self.subTest(config=config), \
                    self.assertRaises(registry.RegistryError):
                registry.validate(config)



class LegacyConfigs(unittest.TestCase):
    """Configs written by earlier versions still load; their routing keys
    are ignored, said once in one line, and left out on the next save."""

    def legacy(self, root):
        return {"schema_version": 1,
                "routing": {"reserve_percent": 10, "auto_handoff": True},
                "accounts": [
                    {"name": "a", "provider": "claude",
                     "home": os.path.join(root, "a"), "reserved": True,
                     "expected_email": "a@example.test",
                     "pinned_usage_org": "abc", "status": "unpaid"},
                    {"name": "b", "provider": "codex",
                     "home": os.path.join(root, "b"),
                     "handoff_group": "one", "shared_desktop": "yes"}]}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"HEADROOM_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, value in (("_LEGACY_SAID", []), ("QUIET_LEGACY", False)):
            patcher = mock.patch.object(registry, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_legacy_config_loads_and_says_so_once(self):
        paths.write_json_atomic(paths.config_path(),
                                self.legacy(self.tmp.name))
        errors = io.StringIO()
        with redirect_stderr(errors):
            registry.load()
            registry.load()
            accounts = registry.accounts()
        lines = errors.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("no longer uses", lines[0])
        for key in ("routing", "reserved", "expected_email"):
            self.assertIn(key, lines[0])
        self.assertNotIn("reserved", accounts[0])
        self.assertNotIn("handoff_group", accounts[1])

    def test_the_next_save_leaves_the_keys_out(self):
        paths.write_json_atomic(paths.config_path(),
                                self.legacy(self.tmp.name))
        with redirect_stderr(io.StringIO()):
            registry.save(registry.load())
        stored = paths.load_json(paths.config_path())
        self.assertNotIn("routing", stored)
        self.assertEqual(set(stored["accounts"][0]),
                         {"name", "provider", "home"})
        self.assertEqual(registry.legacy_keys(stored), [])

    def test_the_status_line_keeps_it_quiet(self):
        paths.write_json_atomic(paths.config_path(),
                                self.legacy(self.tmp.name))
        errors = io.StringIO()
        with mock.patch.object(registry, "QUIET_LEGACY", True), \
                redirect_stderr(errors):
            registry.load()
        self.assertEqual(errors.getvalue(), "")

    def test_a_clean_config_says_nothing(self):
        registry.save({"schema_version": 1, "accounts": [
            {"name": "a", "provider": "claude",
             "home": os.path.join(self.tmp.name, "a")}]})
        errors = io.StringIO()
        with redirect_stderr(errors):
            registry.load()
        self.assertEqual(errors.getvalue(), "")


class Redaction(unittest.TestCase):
    def test_redacts_email(self):
        self.assertEqual(collect.redact_email("paul@x.com"), "p***@x.com")

    def test_non_email_fully_masked(self):
        self.assertEqual(collect.redact_email("not-an-email"), "***")

    def test_none_passthrough(self):
        self.assertIsNone(collect.redact_email(None))


class ResetTimestampUnits(unittest.TestCase):
    """`iso_ep` is the one door provider timestamps enter through. A
    millisecond value must become seconds, not a date thousands of years
    away, and a boolean must never become a 1970 timestamp."""

    def test_a_millisecond_value_is_normalised_to_seconds(self):
        self.assertEqual(collect.iso_ep(1785830400000), 1785830400)

    def test_a_plain_seconds_value_is_untouched(self):
        """The case that proves the threshold does not move real values."""
        self.assertEqual(collect.iso_ep(1785830400), 1785830400)
        self.assertEqual(collect.iso_ep(1785830400.7), 1785830400)

    def test_the_threshold_itself(self):
        """1e11 seconds is the year 5138; 1e11 milliseconds is 1973. No real
        epoch-seconds value can exceed it for ~3000 years and no real
        epoch-milliseconds value since 1973 can fall below it."""
        self.assertEqual(collect.iso_ep(int(1e11) - 1), int(1e11) - 1)
        self.assertEqual(collect.iso_ep(int(1e11) + 1000),
                         int((1e11 + 1000) / 1000.0))

    def test_iso_strings_and_none_are_unchanged(self):
        self.assertEqual(collect.iso_ep("2026-08-01T12:00:00Z"), 1785585600)
        self.assertEqual(collect.iso_ep("2026-08-01T12:00:00+00:00"),
                         1785585600)
        self.assertEqual(collect.iso_ep("2026-08-01T12:00:00"), 1785585600)
        self.assertIsNone(collect.iso_ep(None))
        self.assertIsNone(collect.iso_ep("not a time"))

    def test_a_boolean_never_mints_a_1970_timestamp(self):
        """`bool` is an `int` subclass, so a flag used to become a valid-
        looking epoch of 1 or 0 rather than "no reading"."""
        self.assertIsNone(collect.iso_ep(True))
        self.assertIsNone(collect.iso_ep(False))


class PublicSnapshot(unittest.TestCase):
    def test_error_never_leaks_to_public_note(self):
        snap = {"schema_version": 1, "run_id": "t", "generated": 1,
                "generated_iso": "x", "integrity_warnings": [],
                "accounts": [{
                    "name": "a", "provider": "claude", "ok": False,
                    "error": "FileNotFoundError: /home/secret/.creds",
                    "note": "FileNotFoundError: /home/secret/.creds"}]}
        pub = collect.public_snapshot(snap, redact_emails=True)
        note = pub["accounts"][0].get("note", "")
        self.assertNotIn("secret", note)
        self.assertNotIn("error", pub["accounts"][0])

    def test_redacts_emails_when_asked(self):
        snap = {"schema_version": 1, "run_id": "t", "generated": 1,
                "generated_iso": "x", "integrity_warnings": [],
                "accounts": [{"name": "a", "provider": "claude",
                              "email": "paul@x.com", "ok": True}]}
        pub = collect.public_snapshot(snap, redact_emails=True)
        self.assertEqual(pub["accounts"][0]["email"], "p***@x.com")


class CodexWindowMapping(unittest.TestCase):
    """The app-server reports windows by real duration and omits any that is
    not a current constraint, so 5h/7d must be bucketed by windowDurationMins,
    never by primary/secondary position."""

    def test_standard_primary_secondary(self):
        rl = {"primary": {"usedPercent": 12, "windowDurationMins": 300},
              "secondary": {"usedPercent": 88, "windowDurationMins": 10080}}
        w = collect.codex_windows(rl, now=1000)
        self.assertEqual(w["5h"]["used_percent"], 12.0)
        self.assertEqual(w["7d"]["used_percent"], 88.0)

    def test_a_missing_5h_is_left_out(self):
        # When only the weekly window is reported, an absent 5h is OMITTED,
        # never shown as 0%.
        rl = {"primary": {"usedPercent": 16, "windowDurationMins": 10080},
              "secondary": None}
        w = collect.codex_windows(rl, now=1000)
        self.assertEqual(w["7d"]["used_percent"], 16.0)
        self.assertNotIn("5h", w)

    def test_only_reports_present_windows(self):
        # a lone 5h reports 5h only; the weekly is not made up either
        rl = {"primary": {"usedPercent": 40, "windowDurationMins": 300}}
        w = collect.codex_windows(rl, now=1000)
        self.assertEqual(w["5h"]["used_percent"], 40.0)
        self.assertNotIn("7d", w)

    def test_scoped_bucket_becomes_scoped_row(self):
        # a model-scoped bucket (limitName "GPT-5.3-Codex-Spark") rides alongside
        # the codex windows as a scoped:<codename> weekly row -- the verbose name
        # is shortened to its trailing codename ("Spark") for a compact label.
        rl = {"primary": {"usedPercent": 7, "windowDurationMins": 10080},
              "secondary": None}
        scoped = {"codex_bengalfox": {
            "limitName": "GPT-5.3-Codex-Spark",
            "primary": {"usedPercent": 3, "windowDurationMins": 10080},
            "secondary": None}}
        w = collect.codex_windows(rl, now=1000, scoped_limits=scoped)
        self.assertEqual(w["7d"]["used_percent"], 7.0)
        self.assertNotIn("5h", w)
        self.assertNotIn("scoped:GPT-5.3-Codex-Spark", w)
        self.assertEqual(w["scoped:Spark"]["used_percent"], 3.0)
        self.assertEqual(w["scoped:Spark"]["window_minutes"], 10080)

    def test_scoped_bucket_without_weekly_is_skipped(self):
        # a scoped bucket carrying no usable weekly window is dropped, never
        # rendered as an empty/unknown scoped column.
        rl = {"primary": {"usedPercent": 7, "windowDurationMins": 10080}}
        scoped = {"x": {"limitName": "Weird", "primary": None,
                        "secondary": None}}
        w = collect.codex_windows(rl, now=1000, scoped_limits=scoped)
        self.assertNotIn("scoped:Weird", w)

    def test_empty_payload_is_an_error_not_zero(self):
        # an empty answer proves nothing: it is never shown as 0% used
        with self.assertRaises(collect.ReadError) as caught:
            collect.codex_windows({}, now=1000)
        self.assertEqual(caught.exception.code, "codex_no_windows")

    def test_unrecognized_durations_only_is_an_error(self):
        rl = {"primary": {"usedPercent": 10, "windowDurationMins": 60}}
        with self.assertRaises(collect.ReadError):
            collect.codex_windows(rl, now=1000)


class CollectionLockOrdering(unittest.TestCase):
    def test_collector_locks_before_loading_registry_and_never_scans_tokens(self):
        config = {"schema_version": 1, "accounts": [_account("a")]}
        observed = []

        def guarded_load():
            with open(paths.collect_lock_path(), "a") as handle:
                if not locks.exclusive(handle, blocking=False):
                    observed.append(True)
                else:
                    observed.append(False)
                    locks.unlock(handle)
            return config

        snapshot = {"schema_version": 1, "run_id": "fixture", "generated": 1,
                    "generated_iso": "fixture", "accounts": []}
        with tempfile.TemporaryDirectory() as root, \
                mock.patch.dict(os.environ, {"HEADROOM_DIR": root}), \
                mock.patch.object(registry, "load", side_effect=guarded_load), \
                mock.patch.object(collect, "collect", return_value=snapshot), \
                mock.patch.object(registry, "dashboard_settings",
                                  return_value={"redact_emails": True}), \
                mock.patch.object(tokens, "collect",
                                  side_effect=AssertionError("token scan")):
            collect.run_collect(quiet=True)
        # Initial collection and the locked ID backfill stay inside the
        # collection lock, and run_collect itself does no token work.
        self.assertEqual(observed, [True, True])


class RemoveCommand(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"HEADROOM_DIR": self.temp.name})
        self.env.start()
        self.home_a = os.path.join(self.temp.name, "home-a")
        self.home_b = os.path.join(self.temp.name, "home-b")
        os.makedirs(self.home_a)
        os.makedirs(self.home_b)
        self.credential = os.path.join(self.home_a, "settings.json")
        with open(self.credential, "w") as handle:
            json.dump({"statusLine": {"type": "command"}}, handle)
        registry.save({"schema_version": 1, "dashboard": {"title": "keep"},
                       "accounts": [
                           {"id": _slot_id("a"), "name": "a",
                            "provider": "claude", "home": self.home_a},
                           {"id": _slot_id("b"), "name": "b",
                            "provider": "claude", "home": self.home_b},
                       ]})

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def _write_state(self):
        private = {"schema_version": 1, "run_id": "fixture",
                   "generated": int(time.time()), "generated_iso": "fixture",
                   "accounts": [_claude_row("a"), _claude_row("b")],
                   "integrity_warnings": [
                       "a and b show the same email address",
                       "unrelated warning"]}
        public = collect.public_snapshot(private, redact_emails=True)
        paths.write_json_atomic(paths.private_snapshot_path(), private)
        paths.write_json_atomic(paths.public_snapshot_path(), public, mode=0o644)
        history.append_snapshot(public, now=int(time.time()))
        paths.write_json_atomic(paths.token_scan_state_path(), {
            "schema_version": tokens.SCHEMA_VERSION,
            "last_scan": int(time.time()),
            "files": {
                _slot_id("a"): {"projects/a.jsonl": {
                    "provider": "claude", "days": {}}},
                _slot_id("b"): {"projects/b.jsonl": {
                    "provider": "claude", "days": {}}},
            },
        })
        paths.write_json_atomic(paths.token_daily_path(), {
            "schema_version": tokens.SCHEMA_VERSION,
            "generated": int(time.time()), "partial": False,
            "failed_file_count": 0,
            "accounts": {
                _slot_id("a"): {"2026-07-15": {}},
                _slot_id("b"): {"2026-07-15": {}},
            },
        })

    def test_remove_preserves_home_and_non_target_state(self):
        self._write_state()
        with mock.patch.object(collect, "collection_lock",
                               wraps=collect.collection_lock) as locked, \
                mock.patch.object(sys.stdin, "isatty", return_value=False), \
                redirect_stdout(io.StringIO()):
            code = collect.cmd_remove(["a", "--yes"])
        self.assertEqual(code, 0)
        locked.assert_called_once_with()
        self.assertEqual([entry["name"] for entry in registry.load()["accounts"]],
                         ["b"])
        self.assertEqual(registry.load()["dashboard"], {"title": "keep"})
        self.assertTrue(os.path.isdir(self.home_a))
        self.assertTrue(os.path.exists(self.credential))
        self.assertEqual([row["name"] for row in
                          paths.load_json(paths.private_snapshot_path())["accounts"]],
                         ["b"])
        public = paths.load_json(paths.public_snapshot_path())
        self.assertEqual([row["name"] for row in public["accounts"]], ["b"])
        self.assertEqual(paths.load_json(paths.private_snapshot_path())["integrity_warnings"],
                         ["unrelated warning"])
        self.assertEqual(public["integrity_warnings"], ["unrelated warning"])
        history_rows = history.load_series(1, {_slot_id("b")})
        self.assertEqual(len(history_rows), 1)
        self.assertEqual([row["name"] for row in history_rows[0]["accounts"]],
                         ["b"])
        token_state = paths.load_json(paths.token_scan_state_path())
        token_daily = paths.load_json(paths.token_daily_path())
        self.assertEqual(list(token_state["files"]), [_slot_id("b")])
        self.assertEqual(list(token_daily["accounts"]), [_slot_id("b")])

    def test_remove_rejects_noninteractive_without_yes_unknown_and_final(self):
        with mock.patch.object(sys.stdin, "isatty", return_value=False), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(collect.cmd_remove(["a"]), 2)
            self.assertEqual(collect.cmd_remove(["missing", "--yes"]), 2)
        self.assertEqual(len(registry.load()["accounts"]), 2)
        registry.save({"schema_version": 1, "accounts": [
            {"name": "a", "provider": "claude", "home": self.home_a}]})
        with mock.patch.object(sys.stdin, "isatty", return_value=False), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(collect.cmd_remove(["a", "--yes"]), 2)
        self.assertEqual(len(registry.load()["accounts"]), 1)

    def test_history_hygiene_runs_after_registry_and_snapshots_commit(self):
        self._write_state()
        def assert_committed(slot_id, name):
            self.assertEqual(slot_id, _slot_id("a"))
            self.assertEqual(name, "a")
            self.assertEqual([entry["name"] for entry in
                              registry.load()["accounts"]], ["b"])
            for path in (paths.private_snapshot_path(),
                         paths.public_snapshot_path()):
                self.assertEqual([entry["name"] for entry in
                                  paths.load_json(path)["accounts"]], ["b"])

        with mock.patch.object(history, "remove_account",
                               side_effect=assert_committed) as purge:
            removed = collect.remove_slot("a")
        self.assertEqual(removed["name"], "a")
        purge.assert_called_once_with(_slot_id("a"), "a")

    def test_token_purge_takes_token_lock_and_runs_after_registry_commit(self):
        self._write_state()
        original = tokens.remove_account

        def assert_committed(slot_id):
            self.assertEqual(slot_id, _slot_id("a"))
            self.assertEqual([entry["name"] for entry in
                              registry.load()["accounts"]], ["b"])
            return original(slot_id)

        with mock.patch.object(tokens, "remove_account",
                               side_effect=assert_committed) as purge, \
                mock.patch.object(tokens, "scan_lock",
                                  wraps=tokens.scan_lock) as locked:
            removed = collect.remove_slot("a")
        self.assertEqual(removed["name"], "a")
        purge.assert_called_once_with(_slot_id("a"))
        locked.assert_called_once_with(blocking=True)

    def test_history_purge_failure_warns_but_removal_succeeds(self):
        self._write_state()
        history_file = paths.history_path()
        errors = io.StringIO()
        with mock.patch.object(
                history, "remove_account", side_effect=OSError("disk full")), \
                redirect_stderr(errors):
            removed = collect.remove_slot("a")
        message = errors.getvalue()
        self.assertEqual(removed["name"], "a")
        self.assertIn("the slot is removed", message)
        self.assertIn(history_file, message)
        self.assertIn("history purge", message)
        self.assertEqual([entry["name"] for entry in registry.load()["accounts"]],
                         ["b"])
        for path in (paths.private_snapshot_path(),
                     paths.public_snapshot_path()):
            self.assertEqual([entry["name"] for entry in
                              paths.load_json(path)["accounts"]], ["b"])

    def test_token_purge_failure_warns_but_removal_succeeds(self):
        self._write_state()
        errors = io.StringIO()
        with mock.patch.object(
                tokens, "remove_account", side_effect=OSError("disk full")), \
                redirect_stderr(errors):
            removed = collect.remove_slot("a")
        self.assertEqual(removed["name"], "a")
        self.assertIn("token purge", errors.getvalue())
        self.assertIn(paths.tokens_dir(), errors.getvalue())

    def test_snapshot_failure_is_reported_with_the_history_warning(self):
        self._write_state()
        original_write = paths.write_json_atomic

        def fail_private(path, value, mode=0o600):
            if path == paths.private_snapshot_path():
                raise OSError("snapshot crash")
            return original_write(path, value, mode=mode)

        with mock.patch.object(paths, "write_json_atomic",
                               side_effect=fail_private), \
                mock.patch.object(history, "remove_account",
                                  side_effect=OSError("disk full")) as purge, \
                self.assertRaises(RuntimeError) as raised:
            collect.remove_slot("a")
        purge.assert_called_once_with(_slot_id("a"), "a")
        message = str(raised.exception)
        self.assertIn("private snapshot cleanup", message)
        self.assertIn("snapshot crash", message)
        self.assertIn("history purge", message)
        self.assertIn("disk full", message)
        self.assertEqual([entry["name"] for entry in registry.load()["accounts"]],
                         ["b"])
        public = paths.load_json(paths.public_snapshot_path())
        self.assertEqual([row["name"] for row in public["accounts"]], ["b"])

    def test_registry_removal_without_purge_hides_dead_id_immediately(self):
        self._write_state()
        registry.remove_account("a")
        self.assertTrue(any(account["name"] == "a"
                            for value in history._read_rows(paths.history_path())
                            for account in value["accounts"]))
        served = history.load_series(1, {_slot_id("b")})
        self.assertEqual({account["name"] for value in served
                          for account in value["accounts"]}, {"b"})

    def test_same_name_add_gets_a_new_id(self):
        self._write_state()
        old_id = registry.remove_account("a")["id"]
        added = connect.add_account(
            registry.load(), "a", "claude", self.home_a)
        self.assertRegex(added["id"], r"^[0-9a-f]{12,32}$")
        self.assertNotEqual(added["id"], old_id)


class DashboardRemovalOrdering(unittest.TestCase):
    def test_dashboard_cannot_republish_snapshot_after_remove(self):
        with tempfile.TemporaryDirectory() as root, \
                mock.patch.dict(os.environ, {"HEADROOM_DIR": root}):
            home_a = os.path.join(root, "home-a")
            home_b = os.path.join(root, "home-b")
            registry.save({"schema_version": 1, "accounts": [
                {"name": "a", "provider": "claude", "home": home_a},
                {"name": "b", "provider": "claude", "home": home_b},
            ]})
            private = {
                "schema_version": 1,
                "run_id": "fixture",
                "generated": int(time.time()),
                "generated_iso": "fixture",
                "accounts": [_claude_row("a"), _claude_row("b")],
                "integrity_warnings": [],
            }
            paths.write_json_atomic(paths.private_snapshot_path(), private)
            paths.write_json_atomic(
                paths.public_snapshot_path(),
                collect.public_snapshot(private, redact_emails=True), mode=0o644)

            loaded = threading.Event()
            release_dashboard = threading.Event()
            removed = threading.Event()
            dashboard_result = []
            remove_result = []
            original_load = paths.load_json
            original_remove = registry.remove_account

            def delayed_load(path):
                if path == paths.private_snapshot_path():
                    loaded.set()
                    self.assertTrue(release_dashboard.wait(2))
                return original_load(path)

            def marked_remove(name):
                removed.set()
                return original_remove(name)

            with mock.patch.object(paths, "load_json", side_effect=delayed_load), \
                    mock.patch.object(dashboard, "build"), \
                    mock.patch.object(registry, "remove_account",
                                      side_effect=marked_remove):
                dashboard_thread = threading.Thread(
                    target=lambda: dashboard_result.append(
                        __main__._dispatch(["dashboard"])))
                dashboard_thread.start()
                self.assertTrue(loaded.wait(2))
                remove_thread = threading.Thread(
                    target=lambda: remove_result.append(collect.remove_slot("a")))
                remove_thread.start()
                self.assertFalse(removed.wait(0.1))
                release_dashboard.set()
                dashboard_thread.join(2)
                remove_thread.join(2)

            self.assertFalse(dashboard_thread.is_alive())
            self.assertFalse(remove_thread.is_alive())
            self.assertEqual(dashboard_result, [0])
            self.assertEqual(remove_result[0]["name"], "a")
            self.assertTrue(removed.is_set())
            public = paths.load_json(paths.public_snapshot_path())
            self.assertEqual([row["name"] for row in public["accounts"]], ["b"])


if __name__ == "__main__":
    unittest.main()
