"""Filesystem layout and atomic JSON I/O.

Everything headroom owns lives under one directory (default ``~/.headroom``,
override with ``HEADROOM_DIR``):

    config.json            the accounts you listed + dashboard preferences
    state/                 snapshots, history, token statistics (private)
    state/claude-readings/ the Claude readings the status line stores
    state/public/          the sanitized snapshot + dashboard build
"""
import json
import os
import stat
import tempfile


def env_int(name, default):
    """A tolerant module level env int: a malformed value falls back to the
    default instead of raising at import time, so a stray variable such as
    HEADROOM_SERVE_MAX_AGE=bad cannot stop every command."""
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return int(default)


def base_dir():
    raw = os.environ.get("HEADROOM_DIR") or "~/.headroom"
    expanded = os.path.expanduser(raw)
    # A relative HEADROOM_DIR would resolve against the current directory and
    # scatter state per working folder. Refuse it rather than guess.
    if not os.path.isabs(expanded):
        raise ValueError(
            f"HEADROOM_DIR must be an absolute path (got {raw!r})")
    return os.path.abspath(expanded)


def ensure_private(directory):
    os.makedirs(directory, exist_ok=True)
    chmod_private(directory, 0o700)
    return directory


def _apply_mode(target, mode, stat_fn, chmod_fn):
    """chmod ``target`` to ``mode`` only when that changes something."""
    try:
        current = stat.S_IMODE(stat_fn(target).st_mode)
    except OSError:
        # unreadable: fall through so the chmod raises what it always raised
        chmod_fn(target, mode)
        return
    if current != mode:
        chmod_fn(target, mode)


def chmod_private(path, mode):
    """Apply owner-only permissions where POSIX modes are meaningful."""
    if os.name != "nt":
        _apply_mode(path, mode, os.stat, os.chmod)


def fchmod_private(descriptor, mode):
    """Descriptor form of :func:`chmod_private`; a no-op on Windows."""
    if os.name != "nt":
        _apply_mode(descriptor, mode, os.fstat, os.fchmod)


def config_path():
    return os.path.join(base_dir(), "config.json")


def state_dir():
    return os.path.join(base_dir(), "state")


def public_dir():
    return os.path.join(state_dir(), "public")


def history_dir():
    return os.path.join(state_dir(), "history")


def history_path():
    return os.path.join(history_dir(), "usage-history.jsonl")


def tokens_dir():
    return os.path.join(state_dir(), "tokens")


def token_scan_state_path():
    return os.path.join(tokens_dir(), "scan-state.json")


def token_daily_path():
    return os.path.join(tokens_dir(), "daily.json")


def token_scan_lock_path():
    return os.path.join(tokens_dir(), "scan.lock")


def private_snapshot_path():
    return os.path.join(state_dir(), "usage-private.json")


def public_snapshot_path():
    return os.path.join(public_dir(), "usage.json")


def collect_lock_path():
    return os.path.join(state_dir(), "collect.lock")


def load_json(path):
    try:
        with open(path) as handle:
            return json.load(handle)
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def write_json_atomic(path, value, mode=0o600):
    """Write JSON so readers never see a partial file: write a temporary
    file in the same folder, flush it to disk, then rename it into place."""
    ensure_private(base_dir())
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=".headroom-", suffix=".json.tmp", dir=directory
    )
    try:
        fchmod_private(descriptor, mode)
        # byte-exact output on every platform: UTF-8 and bare \n; Windows
        # text-mode CRLF translation and locale encodings would otherwise
        # shift the byte offsets and sizes the persistence math depends on
        with os.fdopen(descriptor, "w", encoding="utf-8",
                       newline="\n") as handle:
            json.dump(value, handle, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
