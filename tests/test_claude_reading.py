"""The Claude reading that comes from Claude Code's own status line input.

Every home here is invented inside a temporary folder.
"""
import io
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tests  # noqa: E402,F401 hermetic bootstrap; see tests/__init__.py

from headroom import paths, readings, registry, statusline  # noqa: E402


def read_json(path):
    with open(path) as handle:
        return json.load(handle)


def write_json(path, value):
    with open(path, "w") as handle:
        json.dump(value, handle)


def payload(five=None, seven=None, extra=None):
    limits = {}
    if five is not None:
        limits["five_hour"] = {"used_percentage": five[0], "resets_at": five[1]}
    if seven is not None:
        limits["seven_day"] = {"used_percentage": seven[0],
                               "resets_at": seven[1]}
    limits.update(extra or {})
    return {"session_id": "abc", "model": {"display_name": "Opus"},
            "rate_limits": limits}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.home = os.path.join(self.root, "homes", "work")
        os.makedirs(self.home)
        self.fake_user_home = os.path.join(self.root, "user")
        os.makedirs(os.path.join(self.fake_user_home, ".claude"))
        patcher = mock.patch.dict(os.environ, {
            "HEADROOM_DIR": os.path.join(self.root, "state-root"),
            "HOME": self.fake_user_home})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.now = 1_800_000_000
        self.env = {"CLAUDE_CONFIG_DIR": self.home}


class WritingTheReading(Base):
    def test_a_reading_is_written_for_the_session_home(self):
        path = readings.write_reading(
            payload((42.5, self.now + 3600), (17, self.now + 86400)),
            self.env, self.now)
        self.assertTrue(path.startswith(paths.state_dir()))
        record = read_json(path)
        self.assertEqual(record["home"], os.path.realpath(self.home))
        self.assertEqual(record["captured_at"], self.now)
        self.assertEqual(record["windows"]["5h"], {
            "used_percent": 42.5, "resets_at": self.now + 3600,
            "window_minutes": 300})
        self.assertEqual(record["windows"]["7d"]["used_percent"], 17.0)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_the_default_home_is_used_when_no_config_dir_is_set(self):
        path = readings.write_reading(payload((10, self.now + 60)), {},
                                      self.now)
        self.assertEqual(path, readings.reading_path(
            os.path.join(self.fake_user_home, ".claude")))
        self.assertIsNotNone(readings.load_reading(
            os.path.join(self.fake_user_home, ".claude")))
        self.assertIsNone(readings.load_reading(self.home))

    def test_no_rate_limits_writes_nothing_and_keeps_the_old_record(self):
        readings.write_reading(payload((30, self.now + 60)), self.env,
                               self.now)
        for document in ({}, {"rate_limits": None}, {"rate_limits": {}},
                         None, [], {"rate_limits": {"five_hour": "x"}}):
            self.assertIsNone(readings.write_reading(
                document, self.env, self.now + 500))
        record = readings.load_reading(self.home)
        self.assertEqual(record["captured_at"], self.now)
        self.assertEqual(record["windows"]["5h"]["used_percent"], 30.0)

    def test_a_missing_window_is_tolerated(self):
        readings.write_reading(payload(five=(5, self.now + 60)), self.env,
                               self.now)
        record = readings.load_reading(self.home)
        self.assertEqual(set(record["windows"]), {"5h"})

    def test_extra_windows_are_tolerated(self):
        readings.write_reading(payload(
            (5, self.now + 60), (6, self.now + 600),
            extra={"seven_day_opus": {"used_percentage": 70,
                                      "resets_at": self.now + 900},
                   "something_new": {"used_percentage": 1},
                   "seven_day_bad label": {"used_percentage": 3},
                   "seven_day_sonnet": "not an object"}),
            self.env, self.now)
        windows = readings.load_reading(self.home)["windows"]
        self.assertEqual(set(windows), {"5h", "7d", "scoped:Opus"})
        self.assertEqual(windows["scoped:Opus"]["used_percent"], 70.0)

    def test_malformed_values_are_dropped_not_guessed(self):
        readings.write_reading(payload(
            (150, self.now + 60), (True, self.now + 60),
            extra={"seven_day_opus": {"used_percentage": float("nan")}}),
            self.env, self.now)
        self.assertIsNone(readings.load_reading(self.home))
        readings.write_reading(payload((20, "soon")), self.env, self.now)
        window = readings.load_reading(self.home)["windows"]["5h"]
        self.assertEqual(window["used_percent"], 20.0)
        self.assertIsNone(window["resets_at"])

    def test_milliseconds_are_read_as_seconds(self):
        readings.write_reading(payload((20, (self.now + 60) * 1000)),
                               self.env, self.now)
        window = readings.load_reading(self.home)["windows"]["5h"]
        self.assertEqual(window["resets_at"], self.now + 60)

    def test_the_write_is_atomic_and_leaves_no_temporary_file(self):
        readings.write_reading(payload((20, self.now + 60)), self.env,
                               self.now)
        leftovers = [name for name in os.listdir(readings.readings_dir())
                     if not name.endswith(".json")]
        self.assertEqual(leftovers, [])
        with mock.patch.object(paths.os, "replace",
                               side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                readings.write_reading(payload((90, self.now + 60)),
                                       self.env, self.now + 10)
        self.assertEqual(readings.load_reading(self.home)["windows"]["5h"][
            "used_percent"], 20.0)
        self.assertEqual(
            [name for name in os.listdir(readings.readings_dir())
             if not name.endswith(".json")], [])

    def test_a_record_for_another_home_is_not_accepted(self):
        path = readings.write_reading(payload((20, self.now + 60)),
                                      self.env, self.now)
        record = read_json(path)
        record["home"] = "/somewhere/else"
        write_json(path, record)
        self.assertIsNone(readings.load_reading(self.home))


class TheReadingOverTime(Base):
    def test_a_window_past_its_reset_reads_unknown(self):
        readings.write_reading(
            payload((80, self.now + 60), (40, self.now + 86400)),
            self.env, self.now)
        record = readings.load_reading(self.home)
        later = readings.windows_at(record, self.now + 120)
        self.assertIsNone(later["5h"]["used_percent"])
        self.assertTrue(later["5h"]["reset_passed"])
        self.assertEqual(later["7d"]["used_percent"], 40.0)
        self.assertEqual(later["7d"]["observed_at"], self.now)

    def test_an_old_reading_keeps_its_value(self):
        readings.write_reading(payload((80, None), (40, None)), self.env,
                               self.now)
        record = readings.load_reading(self.home)
        much_later = readings.windows_at(record, self.now + 30 * 86400)
        self.assertEqual(much_later["5h"]["used_percent"], 80.0)


class StatusLineCommand(Base):
    def run_main(self, stdin_text, env=None):
        out = io.StringIO()
        with mock.patch.dict(os.environ, env or self.env), \
                mock.patch.object(sys, "stdin", io.StringIO(stdin_text)), \
                redirect_stdout(out):
            code = statusline.main()
        return code, out.getvalue()

    def test_it_writes_the_reading_and_prints_what_is_left(self):
        registry.save({"schema_version": 1, "accounts": [
            {"name": "work", "provider": "claude", "home": self.home}]})
        now = int(time.time())
        code, line = self.run_main(json.dumps(
            payload((25, now + 3600), (60, now + 86400))))
        self.assertEqual(code, 0)
        self.assertIn("work", line)
        self.assertIn("5h 75% left", line)
        self.assertIn("7d 40% left", line)
        self.assertIsNotNone(readings.load_reading(self.home))

    def test_without_a_reading_it_says_so_plainly(self):
        code, line = self.run_main("{}")
        self.assertEqual(code, 0)
        self.assertIn("no reading yet", line)

    def test_bad_input_still_prints_a_line(self):
        for text in ("", "not json", "[1, 2]", '{"rate_limits": 5}'):
            code, line = self.run_main(text)
            self.assertEqual(code, 0)
            self.assertTrue(line.strip())

    def test_a_window_past_its_reset_says_unknown(self):
        now = int(time.time())
        readings.write_reading(payload((50, now - 5), (20, now + 86400)),
                               self.env, now - 600)
        code, line = self.run_main("{}")
        self.assertIn("5h unknown", line)
        self.assertIn("7d 80% left", line)

    def test_an_older_reading_shows_its_age(self):
        now = int(time.time())
        readings.write_reading(payload((50, now + 86400)), self.env,
                               now - 600)
        code, line = self.run_main("{}")
        self.assertIn("5h 50% left", line)
        self.assertIn("10m ago", line)

    def test_a_storage_failure_does_not_stop_the_line(self):
        now = int(time.time())
        with mock.patch.object(readings, "write_reading",
                               side_effect=OSError("read only")):
            code, line = self.run_main(json.dumps(
                payload((25, now + 3600))))
        self.assertEqual(code, 0)
        self.assertIn("no reading yet", line)


if __name__ == "__main__":
    unittest.main()
