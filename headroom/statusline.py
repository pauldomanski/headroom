"""Claude Code status line: what is left on this account, at the bottom of
every session, and the source of headroom's Claude readings.

Claude Code runs the status line command with a JSON document on standard
input. When that document carries ``rate_limits``, this command stores the
reading for the config home the session runs on (see readings.py), then
prints one line. It never collects, never reads a sign in and never fails:
whatever goes wrong, a line is printed and the exit code is 0.

Add it in the Claude Code settings file of each account you list
(``<config home>/settings.json``, by default ``~/.claude/settings.json``)::

    {"statusLine": {"type": "command", "command": "headroom statusline"}}
"""
import json
import os
import sys
import time

from . import readings, registry

GREEN, YELLOW, RED, DIM, RESET = (
    "\x1b[32m", "\x1b[33m", "\x1b[31m", "\x1b[2m", "\x1b[0m")


def color(left):
    """Tone by what is LEFT: the same three steps as the dashboard."""
    if left is None:
        return DIM
    if left >= 60:
        return GREEN
    if left >= 25:
        return YELLOW
    return RED


def window_text(windows, key, label):
    window = (windows or {}).get(key) or {}
    used = window.get("used_percent")
    if used is None:
        state = "unknown" if window.get("reset_passed") else "?"
        return f"{DIM}{label} {state}{RESET}"
    left = round(100 - float(used))
    return f"{color(left)}{label} {left}% left{RESET}"


def age_text(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"


def account_name(home):
    """The name the person gave this config home, or None."""
    quiet = registry.QUIET_LEGACY
    registry.QUIET_LEGACY = True  # stderr is not shown in a status line
    try:
        wanted = readings.canonical_home(home)
        for account in registry.accounts():
            if account["provider"] == "claude" \
                    and readings.canonical_home(account["home"]) == wanted:
                return account["name"]
    except Exception:  # noqa: BLE001 a status line must always print
        return None
    finally:
        registry.QUIET_LEGACY = quiet
    return None


def render(payload, environ=None, now=None):
    """Store the reading if there is one, and return the line to print."""
    now = time.time() if now is None else now
    home = readings.session_home(environ)
    try:
        readings.write_reading(payload, environ, now)
    except Exception:  # noqa: BLE001 storing may fail; the line may not
        pass
    record = readings.load_reading(home)
    parts = []
    name = account_name(home)
    if name:
        parts.append(name)
    if record is None:
        parts.append(f"{DIM}headroom: no reading yet (it comes with "
                     f"Claude Code's first answer){RESET}")
        return " · ".join(parts)
    windows = readings.windows_at(record, now)
    parts.append(window_text(windows, "5h", "5h"))
    parts.append(window_text(windows, "7d", "7d"))
    age = now - record["captured_at"]
    if age >= 60:
        parts.append(f"{DIM}{age_text(age)}{RESET}")
    return " · ".join(parts)


def main():
    payload = None
    try:
        payload = json.load(sys.stdin)
    except (ValueError, OSError, UnicodeDecodeError):
        pass
    try:
        line = render(payload, os.environ)
    except Exception:  # noqa: BLE001 a status line must always print
        line = f"{DIM}headroom{RESET}"
    print(line)
    return 0
