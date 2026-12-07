"""Read what is left in every listed account's plan windows.

Two sources, and only these:

* Claude: the record ``headroom statusline`` keeps from the JSON that Claude
  Code itself hands to its status line command (see readings.py). The
  collector only reads those records back. An account with no record says
  so, an old record keeps its value and shows its age, and a window whose
  reset time has passed reads as unknown.
* Codex: the ``codex`` program's own app-server. The collector starts
  ``codex app-server`` with CODEX_HOME set to the account's folder, asks for
  the rate limits and the account (``account/rateLimits/read`` and
  ``account/read``), and ends it.

The email shown for an account comes from Claude Code's settings file
``.claude.json`` (its ``oauthAccount`` block, which holds no secret) or from
the app-server's account answer. Without either, the page shows the name the
person typed. Nothing here opens a sign in file, a token, a password store or a
network address.

Snapshots are written atomically. A private snapshot keeps every field; a
public projection with optional email redaction feeds the dashboard.
"""
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

from . import history, locks, paths, readings, registry, tokens

# A reading older than this is shown with its age, as stale.
OBSERVATION_MAX_AGE = paths.env_int("HEADROOM_OBSERVATION_MAX_AGE", 1800)
CODEX_APPSERVER_TIMEOUT = paths.env_int("HEADROOM_CODEX_APPSERVER_TIMEOUT", 25)
STATUS_MAX_AGE = paths.env_int("HEADROOM_STATUS_MAX_AGE", 300)
SCHEMA_VERSION = 1

PUBLIC_FIELDS = {
    "id", "name", "email", "provider", "plan", "ok", "note", "error_code",
    "captured_at", "source", "stale", "windows",
}

NO_READING_NOTE = (
    "No reading yet. Add `headroom statusline` as the status line of this "
    "Claude Code config home, then use Claude Code once on this account.")
HOME_MISSING_NOTE = "The config home folder for this account does not exist."


class ReadError(RuntimeError):
    """A reading could not be taken; ``code`` says why in one word."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def iso_ep(value):
    """Epoch seconds from seconds, milliseconds or an ISO 8601 string."""
    if value is None:
        return None
    # 1e11 seconds is the year 5138 and 1e11 milliseconds is 1973, so the
    # threshold separates the two units for every real date.
    if _number(value):
        return int(value / 1000.0) if value > 1e11 else int(value)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ claude

def _claude_settings_files(home):
    """Where Claude Code keeps ``.claude.json`` for this config home.

    With CLAUDE_CONFIG_DIR set it lives inside the home. The default home
    ``~/.claude`` keeps it one level up, in the user's home folder.
    """
    yield os.path.join(home, ".claude.json")
    if os.path.basename(os.path.abspath(home)) == ".claude":
        yield os.path.join(os.path.dirname(os.path.abspath(home)),
                           ".claude.json")


def claude_email(home):
    """The email in Claude Code's ``oauthAccount`` settings block, or None."""
    for candidate in _claude_settings_files(home):
        document = paths.load_json(candidate)
        if not isinstance(document, dict):
            continue
        block = document.get("oauthAccount")
        if isinstance(block, dict):
            email = block.get("emailAddress")
            if isinstance(email, str) and "@" in email:
                return email
    return None


def claude_row(account, now):
    row = {"id": account.get("id"), "name": account["name"],
           "provider": "claude", "source": "claude_statusline"}
    home = account["home"]
    row["email"] = claude_email(home)
    record = readings.load_reading(home)
    if record is None:
        row["ok"] = False
        if not os.path.isdir(home):
            row["error_code"] = "home_missing"
            row["note"] = HOME_MISSING_NOTE
        else:
            row["error_code"] = "no_reading_yet"
            row["note"] = NO_READING_NOTE
        return row
    captured = int(record["captured_at"])
    row["ok"] = True
    row["captured_at"] = captured
    row["windows"] = readings.windows_at(record, now)
    row["stale"] = now - captured > OBSERVATION_MAX_AGE
    return row


# ------------------------------------------------------------------- codex

# Variables that would make the app-server answer for an API key instead of
# the sign in kept in the account's own CODEX_HOME.
CODEX_ENV_OVERRIDES = ("OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY")

CODEX_AUTH_ERROR_MARKERS = (
    "token_invalidated", "refresh token", "invalid_grant", "unauthorized",
    "401", "login required", "not logged in", "re-login", "login again",
)
CODEX_THROTTLE_MARKERS = (
    "429", "too many requests", "overload", "throttl",
    "temporarily unavailable", "503", "retry later",
)
CODEX_NOTES = {
    "codex_cli_missing": "The `codex` program was not found on PATH.",
    "codex_app_server_spawn_failed": "`codex app-server` could not be started.",
    "codex_app_server_no_response": (
        "`codex app-server` did not answer in time. An older Codex CLI may "
        "not have it; updating Codex helps."),
    "codex_app_server_io_failed": "`codex app-server` stopped while answering.",
    "codex_signed_out": (
        "Codex says this account is not signed in. Run `codex login` with "
        "CODEX_HOME set to this folder."),
    "codex_busy": "Codex asked to try again later.",
    "codex_protocol_error": "`codex app-server` gave an answer headroom could not read.",
    "codex_no_windows": "Codex reported no 5h or weekly window for this account.",
}


def codex_bin():
    return os.environ.get("HEADROOM_CODEX_BIN") or shutil.which("codex")


def codex_env(home):
    env = dict(os.environ)
    for name in CODEX_ENV_OVERRIDES:
        env.pop(name, None)
    env["CODEX_HOME"] = home
    return env


def classify_codex_appserver_error(error):
    try:
        text = json.dumps(error).lower()
    except (TypeError, ValueError):
        text = str(error).lower()
    if any(marker in text for marker in CODEX_AUTH_ERROR_MARKERS):
        return "codex_signed_out"
    if any(marker in text for marker in CODEX_THROTTLE_MARKERS):
        return "codex_busy"
    return "codex_protocol_error"


def codex_app_server_read(home, timeout=None):
    """Ask ``codex app-server`` for this home's rate limits and account.

    The one place headroom starts a program: codex, with CODEX_HOME set to
    the account's folder, for one question over JSON-RPC on stdio. The
    process is ended before this returns. Returns ``{"account", "rate_limits",
    "scoped_limits"}`` or raises ReadError.
    """
    timeout = CODEX_APPSERVER_TIMEOUT if timeout is None else timeout
    binary = codex_bin()
    if not binary:
        raise ReadError("codex_cli_missing")
    try:
        proc = subprocess.Popen(
            [binary, "app-server"], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            env=codex_env(home), bufsize=1)
    except OSError as error:
        raise ReadError("codex_app_server_spawn_failed") from error
    stdin, stdout = proc.stdin, proc.stdout
    responses = {}

    def reader():
        try:
            for line in stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict) and "id" in message:
                    responses[message["id"]] = message
        except (OSError, ValueError):
            pass

    threading.Thread(target=reader, daemon=True).start()

    def send(obj):
        stdin.write(json.dumps(obj) + "\n")
        stdin.flush()

    deadline = time.time() + timeout
    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"clientInfo": {"name": "headroom", "version": "0.3"}}})
        while 1 not in responses and time.time() < deadline:
            time.sleep(0.05)
        send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
        send({"jsonrpc": "2.0", "id": 2,
              "method": "account/rateLimits/read", "params": {}})
        send({"jsonrpc": "2.0", "id": 3, "method": "account/read",
              "params": {}})
        while (2 not in responses or 3 not in responses) \
                and time.time() < deadline:
            time.sleep(0.05)
    except (OSError, ValueError):
        raise ReadError("codex_app_server_io_failed")
    finally:
        _end_process(proc)
    if 2 not in responses:
        raise ReadError("codex_app_server_no_response")
    for request_id in (2, 3):
        error = (responses.get(request_id) or {}).get("error")
        if error:
            raise ReadError(classify_codex_appserver_error(error))
    account = ((responses.get(3) or {}).get("result") or {}).get("account")
    result = responses[2].get("result") or {}
    by_id = result.get("rateLimitsByLimitId") or {}
    rate_limits = by_id.get("codex") or result.get("rateLimits") or {}
    # Other buckets are model scoped limits; each becomes a scoped:<name> row.
    scoped_limits = {key: value for key, value in by_id.items()
                     if key != "codex" and isinstance(value, dict)}
    return {"account": account if isinstance(account, dict) else {},
            "rate_limits": rate_limits if isinstance(rate_limits, dict) else {},
            "scoped_limits": scoped_limits}


def _end_process(proc):
    for handle in (proc.stdin,):
        try:
            handle.close()
        except (OSError, ValueError, AttributeError):
            pass
    try:
        proc.terminate()
        proc.wait(timeout=3)
    except (subprocess.SubprocessError, OSError):
        try:
            proc.kill()
            proc.wait(timeout=3)
        except (subprocess.SubprocessError, OSError):
            pass


def codex_window(window, now):
    """Map an app-server RateLimitWindow to a headroom window."""
    if not isinstance(window, dict):
        return None
    used = window.get("usedPercent")
    if not _number(used) or not 0 <= used <= 100:
        return None
    return {
        "used_percent": float(used),
        "resets_at": iso_ep(window.get("resetsAt")),
        "window_minutes": window.get("windowDurationMins"),
        "observed_at": now,
    }


# The app-server names windows by duration and leaves out a window that is
# not a constraint right now, so the primary slot may hold the weekly one.
CODEX_STANDARD_WINDOWS = {300: "5h", 10080: "7d"}


def codex_scoped_window(bucket, now):
    """A model scoped bucket as ``(short name, weekly window)``, or None."""
    if not isinstance(bucket, dict):
        return None
    name = bucket.get("limitName")
    if not isinstance(name, str) or not name:
        return None
    label = name.rsplit("-", 1)[-1]
    for slot in ("primary", "secondary"):
        mapped = codex_window(bucket.get(slot), now)
        if mapped and mapped.get("window_minutes") == 10080:
            return label, mapped
    return None


def codex_windows(rate_limits, now, scoped_limits=None):
    """headroom windows from an app-server rate limits answer.

    Windows are placed by their real duration, and only windows the server
    reported are returned: an absent one is left out, never shown as 0%.
    An answer with no recognised window raises.
    """
    windows = {}
    for slot in ("primary", "secondary"):
        mapped = codex_window((rate_limits or {}).get(slot), now)
        if mapped is None:
            continue
        key = CODEX_STANDARD_WINDOWS.get(mapped.get("window_minutes"))
        if key and key not in windows:
            windows[key] = mapped
    if not windows:
        raise ReadError("codex_no_windows")
    for bucket in (scoped_limits or {}).values():
        entry = codex_scoped_window(bucket, now)
        if entry:
            name, window = entry
            windows["scoped:" + name] = window
    return windows


CODEX_PLANS = {"pro": "ChatGPT Pro", "plus": "ChatGPT Plus",
               "prolite": "ChatGPT Pro Lite", "free": "Free",
               "team": "ChatGPT Team", "business": "ChatGPT Business",
               "enterprise": "ChatGPT Enterprise", "edu": "ChatGPT Edu"}


def _previous_row(previous, account):
    rows = previous.get("accounts") if isinstance(previous, dict) else None
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("name") == account["name"] \
                and row.get("provider") == account["provider"]:
            return row
    return None


def _past_resets_unknown(windows, now):
    result = {}
    for key, window in (windows or {}).items():
        if not isinstance(window, dict):
            continue
        window = dict(window)
        resets_at = window.get("resets_at")
        if _number(resets_at) and resets_at <= now:
            window["used_percent"] = None
            window["reset_passed"] = True
        result[key] = window
    return result


def codex_row(account, now, previous=None):
    row = {"id": account.get("id"), "name": account["name"],
           "provider": "codex", "source": "codex_app_server"}
    home = account["home"]
    try:
        if not os.path.isdir(home):
            raise ReadError("home_missing")
        read = codex_app_server_read(home)
        answer = read["account"]
        email = answer.get("email")
        row["email"] = email if isinstance(email, str) and "@" in email \
            else None
        plan = answer.get("planType")
        if isinstance(plan, str) and plan:
            row["plan"] = CODEX_PLANS.get(plan.lower(), plan)
        row["windows"] = codex_windows(read["rate_limits"], now,
                                       read.get("scoped_limits"))
        row["captured_at"] = now
        row["stale"] = False
        row["ok"] = True
        return row
    except ReadError as error:
        code = error.code
    note = HOME_MISSING_NOTE if code == "home_missing" \
        else CODEX_NOTES.get(code, "Codex could not be read.")
    old = _previous_row(previous, account)
    if old and old.get("ok") is True and isinstance(old.get("windows"), dict) \
            and _number(old.get("captured_at")) and code != "home_missing":
        # Keep the last reading, with its own time, so it shows its age.
        row["email"] = old.get("email")
        if old.get("plan"):
            row["plan"] = old["plan"]
        row["windows"] = _past_resets_unknown(old["windows"], now)
        row["captured_at"] = int(old["captured_at"])
        row["stale"] = True
        row["ok"] = True
        row["error_code"] = code
        row["note"] = "Could not read Codex just now: " + note
        return row
    row["ok"] = False
    row["error_code"] = code
    row["note"] = note
    return row


# ---------------------------------------------------------------- snapshot

def collect(accounts, previous=None):
    now = int(time.time())
    snapshot = {
        "schema_version": SCHEMA_VERSION,
        "run_id": uuid.uuid4().hex,
        "run_started": now,
        "generated": None,
        "generated_iso": None,
        "accounts": [],
    }
    for account in accounts:
        try:
            if account["provider"] == "claude":
                row = claude_row(account, now)
            else:
                row = codex_row(account, now, previous)
        except Exception as error:  # noqa: BLE001 every account must report
            row = {"id": account.get("id"), "name": account["name"],
                   "provider": account["provider"], "ok": False,
                   # `error` stays private; `note` is published
                   "error": type(error).__name__ + ": " + str(error)[:120],
                   "note": "collector error; see the private snapshot"}
        snapshot["accounts"].append(row)
    snapshot["integrity_warnings"] = []
    completed = int(time.time())
    snapshot["generated"] = completed
    snapshot["generated_iso"] = datetime.fromtimestamp(
        completed, timezone.utc).isoformat().replace("+00:00", "Z")
    return snapshot


def redact_email(address):
    if not address:
        return address
    if "@" not in address:
        return "***"  # redaction never passes an unrecognised value through
    local, _, domain = address.partition("@")
    return (local[0] if local else "") + "***@" + domain


def public_snapshot(snapshot, redact_emails=False):
    accounts = []
    for account in snapshot["accounts"]:
        public = {k: v for k, v in account.items() if k in PUBLIC_FIELDS}
        if account.get("error"):
            public["note"] = "collector error; see the private snapshot"
        if redact_emails:
            public["email"] = redact_email(public.get("email"))
        accounts.append(public)
    return {
        "schema_version": snapshot["schema_version"],
        "run_id": snapshot["run_id"],
        "generated": snapshot["generated"],
        "generated_iso": snapshot["generated_iso"],
        "integrity_warnings": snapshot.get("integrity_warnings", []),
        "accounts": accounts,
    }


@contextlib.contextmanager
def collection_lock(blocking=True):
    """Serialise collection with commands that remove collection state.

    A non blocking collector skips rather than queues behind another one;
    removal waits, so a collector can never republish a removed account.
    """
    lock_path = paths.collect_lock_path()
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    with open(lock_path, "a+") as lock:
        if not locks.exclusive(lock, blocking=blocking):
            yield False
            return
        try:
            yield True
        finally:
            locks.unlock(lock)


def _run_token_scan(scan):
    try:
        scan()
    except Exception as error:  # token statistics never break collection
        try:
            print(f"headroom: token stats scan failed: {error}",
                  file=sys.stderr)
        except Exception:
            pass


def _trigger_token_scan(synchronous):
    """Run CLI scans inline; dashboard scans run on a daemon thread."""
    scan = tokens.collect
    if synchronous:
        _run_token_scan(scan)
        return None
    try:
        worker = threading.Thread(
            target=_run_token_scan, args=(scan,),
            name="headroom-token-scan", daemon=True)
        worker.start()
        return worker
    except Exception as error:  # the thread is optional
        try:
            print(f"headroom: token stats scan failed: {error}",
                  file=sys.stderr)
        except Exception:
            pass
        return None


def run_collect(quiet=False):
    """Full collect run: lock, read, write both snapshots. Returns snapshot."""
    with collection_lock(blocking=False) as locked:
        if not locked:
            if not quiet:
                print("collector already running; skipped")
            return paths.load_json(paths.private_snapshot_path())
        # Load only after the collection lock, so a concurrent remove cannot
        # race an old registry into a fresh snapshot.
        config = registry.load()
        previous = paths.load_json(paths.private_snapshot_path())
        snapshot = collect(registry.accounts(config), previous=previous)
        # Backfill IDs under the config lock against the latest registry;
        # the returned view is the authority for this run's history IDs.
        live_accounts = registry.backfill_ids()
        live_by_name = {account["name"]: account["id"]
                        for account in live_accounts}
        for account in snapshot["accounts"]:
            if account["name"] in live_by_name:
                account["id"] = live_by_name[account["name"]]
        paths.write_json_atomic(paths.private_snapshot_path(), snapshot)
        # reload settings so a redaction change made mid collect governs the
        # published projection; redacted when unset
        settings = registry.dashboard_settings()
        public = public_snapshot(snapshot, settings.get("redact_emails", True))
        paths.write_json_atomic(paths.public_snapshot_path(), public,
                                mode=0o644)
        try:
            history.append_snapshot(
                public, live_ids={account["id"] for account in live_accounts})
        except Exception as error:  # history never breaks collection
            try:
                print(f"headroom: history append failed: {error}",
                      file=sys.stderr)
            except Exception:
                pass
    if not quiet:
        print_status(snapshot)
    return snapshot


# ------------------------------------------------------------------ remove

def _warning_mentions_slot(warning, name):
    return (isinstance(warning, str)
            and name in re.findall(r"[a-z0-9_-]+", warning))


def _prune_snapshot_slot(snapshot, name):
    """Remove one account's rows and warning mentions in place."""
    if not isinstance(snapshot, dict):
        return False
    changed = False
    accounts = snapshot.get("accounts")
    if isinstance(accounts, list):
        kept = [row for row in accounts
                if not (isinstance(row, dict) and row.get("name") == name)]
        if len(kept) != len(accounts):
            snapshot["accounts"] = kept
            changed = True
    warnings = snapshot.get("integrity_warnings")
    if isinstance(warnings, list):
        kept = [warning for warning in warnings
                if not _warning_mentions_slot(warning, name)]
        if len(kept) != len(warnings):
            snapshot["integrity_warnings"] = kept
            changed = True
    return changed


def _load_snapshot_for_removal(path):
    snapshot = paths.load_json(path)
    if snapshot is None and os.path.exists(path):
        raise RuntimeError(f"snapshot unreadable; inspect {path}")
    return snapshot


def remove_slot(name):
    """Stop listing an account and drop its rows from headroom's state.

    The account's config home is never touched.
    """
    with collection_lock():
        private = _load_snapshot_for_removal(paths.private_snapshot_path())
        public = _load_snapshot_for_removal(paths.public_snapshot_path())
        # remove_account reloads under the registry lock; the collection
        # lock covers the whole sequence, so no collector republishes it.
        removed = registry.remove_account(name)
        failures = []
        warnings = []
        try:
            if _prune_snapshot_slot(private, name):
                paths.write_json_atomic(paths.private_snapshot_path(), private)
        except Exception as error:
            failures.append(("private snapshot cleanup", error))
        try:
            if _prune_snapshot_slot(public, name):
                paths.write_json_atomic(paths.public_snapshot_path(), public,
                                        mode=0o644)
        except Exception as error:
            failures.append(("public snapshot cleanup", error))
        try:
            history.remove_account(removed.get("id"), name)
        except Exception as error:
            warnings.append((f"history purge for {paths.history_path()}",
                             error))
        try:
            tokens.remove_account(removed.get("id"))
        except Exception as error:
            warnings.append((f"token purge for {paths.tokens_dir()}", error))
        if failures:
            details = "; ".join(f"{operation}: {error}"
                                for operation, error in failures + warnings)
            raise RuntimeError(
                f"the slot is removed; cleanup failed for account {name!r}: "
                f"{details}") from failures[0][1]
        if warnings:
            details = "; ".join(f"{operation}: {error}"
                                for operation, error in warnings)
            try:
                print(f"headroom: warning: the slot is removed; {details}",
                      file=sys.stderr)
            except Exception:
                pass
        return removed


def cmd_remove(args):
    """CLI: `headroom remove <name> [--yes]`."""
    yes = False
    if len(args) == 2 and args[1] == "--yes" and not args[0].startswith("-"):
        name, yes = args[0], True
    elif len(args) == 1 and not args[0].startswith("-"):
        name = args[0]
    else:
        print("usage: headroom remove <name> [--yes]", file=sys.stderr)
        return 2
    accounts = registry.accounts()
    if not any(account["name"] == name for account in accounts):
        print(f"headroom: no account named {name!r}", file=sys.stderr)
        return 2
    if len(accounts) == 1:
        print("headroom: refusing to remove the only listed account",
              file=sys.stderr)
        return 2
    if not sys.stdin.isatty() and not yes:
        print("headroom: --yes is required when stdin is not a TTY",
              file=sys.stderr)
        return 2
    if not yes:
        answer = input(f"Stop listing '{name}' in headroom? Its config home "
                       "is kept. [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            print("remove cancelled")
            return 1
    try:
        remove_slot(name)
    except registry.RegistryError as error:
        print(f"headroom: {error}", file=sys.stderr)
        return 2
    print(f"removed: {name} (its config home is kept)")
    return 0


# ------------------------------------------------------------------ status

def display_left(window):
    """What is left, the way every surface reads it: "37% left"."""
    if not window or window.get("used_percent") is None:
        return "unknown" if window and window.get("reset_passed") else "-"
    try:
        return "%d%% left" % round(100 - float(window["used_percent"]))
    except (TypeError, ValueError):
        return "-"


def _reset_text(epoch, now):
    if not _number(epoch):
        return "-"
    seconds = int(epoch - now)
    if seconds <= 0:
        return "passed"
    hours, minutes = divmod(seconds // 60, 60)
    if hours >= 24:
        return "in %dd %dh" % (hours // 24, hours % 24)
    return "in %dh %02dm" % (hours, minutes)


def _age_text(seconds):
    if seconds is None:
        return "-"
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "%ds" % seconds
    if seconds < 3600:
        return "%dm" % (seconds // 60)
    if seconds < 86400:
        return "%dh" % (seconds // 3600)
    return "%dd" % (seconds // 86400)


def status_rows(snapshot, now=None):
    """One printable row per account: what is left, when it resets, how old."""
    now = time.time() if now is None else now
    rows = []
    for account in (snapshot or {}).get("accounts", []):
        if not isinstance(account, dict):
            continue
        windows = _past_resets_unknown(account.get("windows") or {}, now)
        captured = account.get("captured_at")
        age = now - captured if _number(captured) else None
        cells = [str(account.get("name", "?")), str(account.get("provider", "?"))]
        for key in ("5h", "7d"):
            window = windows.get(key)
            cells.append(display_left(window))
            cells.append(_reset_text((window or {}).get("resets_at"), now))
        cells.append(_age_text(age))
        cells.append(account.get("note") or "")
        rows.append(cells)
    return rows


def print_status(snapshot, now=None):
    header = ["ACCOUNT", "PROVIDER", "5H LEFT", "5H RESETS", "7D LEFT",
              "7D RESETS", "AGE", "NOTE"]
    rows = [header] + status_rows(snapshot, now)
    widths = [max(len(row[index]) for row in rows)
              for index in range(len(header) - 1)]
    for row in rows:
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths))
              + "  " + row[-1])


def cmd_status(args):
    """CLI: `headroom status`, what is left in every window, as a table."""
    if args:
        print("usage: headroom status", file=sys.stderr)
        return 2
    snapshot = paths.load_json(paths.private_snapshot_path())
    generated = (snapshot or {}).get("generated")
    if not _number(generated) or time.time() - generated > STATUS_MAX_AGE:
        snapshot = run_collect(quiet=True)
    if not snapshot or not snapshot.get("accounts"):
        print("no accounts yet: run `headroom connect` to list one")
        return 1
    print_status(snapshot)
    return 0
