"""Claude usage readings, taken from what Claude Code hands its status line.

Claude Code runs the configured status line command and writes a JSON
document to its standard input. On plans that report limits, and only after
the first answer of a session, that document carries a ``rate_limits``
object::

    "rate_limits": {
      "five_hour": {"used_percentage": 42.0, "resets_at": 1764900000},
      "seven_day": {"used_percentage": 17.0, "resets_at": 1765400000}
    }

``headroom statusline`` passes the document to :func:`write_reading`, which
keeps the windows and the time they were seen, for the config home the
session runs on (``CLAUDE_CONFIG_DIR``, or ``~/.claude`` when it is unset),
in headroom's own state folder. The collector reads the record back with
:func:`load_reading`. Nothing here reads a sign in, a token or the network.

Tolerance: a missing ``rate_limits`` object, a missing window, extra windows
and malformed values are all accepted. Only well formed windows are kept;
``seven_day_<model>`` windows become ``scoped:<Model>`` rows and any other
extra window is ignored.
"""
import hashlib
import math
import os
import re
import time

from . import paths

SCHEMA = "headroom_claude_reading@1"
STANDARD_WINDOWS = {"five_hour": ("5h", 300), "seven_day": ("7d", 10080)}
SCOPED_PREFIX = "seven_day_"
_LABEL_RE = re.compile(r"^[a-z0-9_]{1,32}$")


def default_home():
    """The config home Claude Code uses when CLAUDE_CONFIG_DIR is unset."""
    return os.path.join(os.path.expanduser("~"), ".claude")


def session_home(environ=None):
    """The config home of the Claude Code session that started us."""
    environ = os.environ if environ is None else environ
    return environ.get("CLAUDE_CONFIG_DIR") or default_home()


def canonical_home(home):
    return os.path.realpath(os.path.abspath(os.path.expanduser(home)))


def readings_dir():
    return os.path.join(paths.state_dir(), "claude-readings")


def reading_path(home):
    digest = hashlib.sha256(canonical_home(home).encode("utf-8")).hexdigest()
    return os.path.join(readings_dir(), digest[:24] + ".json")


def _number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def _epoch_seconds(value):
    if not _number(value) or value <= 0:
        return None
    # Claude Code sends seconds; a millisecond value is converted, not trusted
    # as a date thousands of years away.
    return int(value / 1000) if value > 1e11 else int(value)


def _scoped_label(key):
    rest = key[len(SCOPED_PREFIX):]
    if not rest or not _LABEL_RE.fullmatch(rest):
        return None
    return " ".join(part.capitalize() for part in rest.split("_") if part)


def parse_rate_limits(payload):
    """The usable windows in a status line document, or None if there are none.

    Each window is ``{"used_percent", "resets_at", "window_minutes"}``.
    """
    if not isinstance(payload, dict):
        return None
    limits = payload.get("rate_limits")
    if not isinstance(limits, dict):
        return None
    windows = {}
    for key, value in limits.items():
        if not isinstance(key, str) or not isinstance(value, dict):
            continue
        if key in STANDARD_WINDOWS:
            name, minutes = STANDARD_WINDOWS[key]
        elif key.startswith(SCOPED_PREFIX) and _scoped_label(key):
            name, minutes = "scoped:" + _scoped_label(key), 10080
        else:
            continue
        used = value.get("used_percentage")
        if not _number(used) or not 0 <= used <= 100:
            continue
        windows[name] = {
            "used_percent": round(float(used), 1),
            "resets_at": _epoch_seconds(value.get("resets_at")),
            "window_minutes": minutes,
        }
    return windows or None


def record_from_payload(payload, home, now=None):
    windows = parse_rate_limits(payload)
    if windows is None:
        return None
    now = int(time.time() if now is None else now)
    return {"schema": SCHEMA, "home": canonical_home(home),
            "captured_at": now, "windows": windows}


def write_reading(payload, environ=None, now=None):
    """Store the reading in a status line document; return the path or None.

    Without a usable ``rate_limits`` object nothing is written, so an older
    record keeps its value and its age.
    """
    home = session_home(environ)
    record = record_from_payload(payload, home, now)
    if record is None:
        return None
    path = reading_path(home)
    paths.ensure_private(paths.state_dir())
    paths.ensure_private(readings_dir())
    paths.write_json_atomic(path, record, mode=0o600)
    return path


def load_reading(home):
    """The stored record for this config home, or None if there is none."""
    record = paths.load_json(reading_path(home))
    if not isinstance(record, dict) or record.get("schema") != SCHEMA:
        return None
    if record.get("home") != canonical_home(home):
        return None
    captured = record.get("captured_at")
    windows = record.get("windows")
    if not _number(captured) or not isinstance(windows, dict):
        return None
    return record


def windows_at(record, now=None):
    """The record's windows as they stand at ``now``.

    A window whose reset time has passed no longer says anything about the
    new window, so its percentage becomes unknown (None), never 0 or 100.
    """
    now = time.time() if now is None else now
    result = {}
    for name, window in (record or {}).get("windows", {}).items():
        if not isinstance(window, dict):
            continue
        used = window.get("used_percent")
        if not _number(used) or not 0 <= used <= 100:
            continue
        resets_at = _epoch_seconds(window.get("resets_at"))
        entry = {"used_percent": float(used), "resets_at": resets_at,
                 "window_minutes": window.get("window_minutes"),
                 "observed_at": int(record["captured_at"])}
        if resets_at is not None and resets_at <= now:
            entry["used_percent"] = None
            entry["reset_passed"] = True
        result[name] = entry
    return result
