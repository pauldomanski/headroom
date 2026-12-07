"""Display-only widget projection and SwiftBar rendering.

The widget contract contains observations only. It is projected from the
sanitized public snapshot, and a window shows a live figure only when its
timestamp and percentage are current; otherwise it shows the last figure
greyed with its age, or nothing when the figure is unknown.
"""
import datetime
import math
import time
import unicodedata
from urllib.parse import urlsplit

from . import paths


SCHEMA = "headroom_widget@1"
TEXT_SCHEMA = "headroom_widget_txt@1"
WINDOW_KEYS = ("5h", "7d")
SNAPSHOT_MAX_AGE = paths.env_int("HEADROOM_SNAPSHOT_MAX_AGE", 900)
OBSERVATION_MAX_AGE = paths.env_int("HEADROOM_OBSERVATION_MAX_AGE", 1800)
SCOPED_PREFIX = "scoped:"
# The age bar a reading is judged against before it shows as stale.
# Codex rows are read on every collect, so they get OBSERVATION_MAX_AGE.
# A Claude reading arrives only while Claude Code is in use (the status line
# writes it), and model scoped weekly pools change slowly, so both get a
# longer bar: one hour, plus the dashboard's five minute serve cache. A stale
# reading is still shown, greyed, with its age; it is never hidden.
SCOPED_OBSERVATION_MAX_AGE = paths.env_int(
    "HEADROOM_SCOPED_OBSERVATION_MAX_AGE", 3600 + 300)
DASHBOARD_HREF = "http://127.0.0.1:8377/"


def _number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def _epoch(value):
    return value if _number(value) else None


def _freshness(snapshot, evaluated_at, force_noncurrent_reason=None):
    if (not isinstance(snapshot, dict)
            or not isinstance(snapshot.get("accounts"), list)):
        return {"state": "held", "age_seconds": None,
                "reason": "invalid_snapshot_shape",
                "evaluated_at": evaluated_at}
    generated = _epoch(snapshot.get("generated")) \
        if isinstance(snapshot, dict) else None
    if generated is None:
        return {"state": "held", "age_seconds": None,
                "reason": "missing_or_invalid_snapshot_time",
                "evaluated_at": evaluated_at}
    age = evaluated_at - generated
    age_seconds = max(0, int(math.floor(age)))
    if age < 0:
        return {"state": "held", "age_seconds": age_seconds,
                "reason": "clock_skew", "evaluated_at": evaluated_at}
    if force_noncurrent_reason:
        return {"state": "stale", "age_seconds": age_seconds,
                "reason": str(force_noncurrent_reason),
                "evaluated_at": evaluated_at}
    if age > SNAPSHOT_MAX_AGE:
        return {"state": "stale", "age_seconds": age_seconds,
                "reason": "snapshot_expired", "evaluated_at": evaluated_at}
    return {"state": "current", "age_seconds": age_seconds,
            "reason": "snapshot_current", "evaluated_at": evaluated_at}


def _observation_max_age(account, scoped=False):
    """The age bar a row's windows are judged against.

    Scoped windows and every window on a Claude row take
    SCOPED_OBSERVATION_MAX_AGE; every other row keeps OBSERVATION_MAX_AGE.
    This is the one place the choice is made, so the account state and the
    per window state cannot disagree.
    """
    if scoped:
        return SCOPED_OBSERVATION_MAX_AGE
    if not isinstance(account, dict) or account.get("provider") != "claude":
        return OBSERVATION_MAX_AGE
    return SCOPED_OBSERVATION_MAX_AGE


def _account_base_state(account, freshness, evaluated_at, scoped=False):
    """The row's verdict, as its account wide windows see it.

    ``scoped=True`` answers for a model scoped weekly window, which differs
    in one place only: the row's ``stale`` flag is an age statement about
    the 5h and 7d numbers, so a scoped window is judged on its own age.
    A row that is not ok, or has a missing or future capture time, or sits
    in a snapshot the feed cannot vouch for, holds every window.
    """
    if freshness["state"] == "held":
        return "held"
    if freshness["state"] == "stale":
        return "stale"
    if not isinstance(account, dict) or account.get("ok") is not True:
        return "held"
    captured_at = _epoch(account.get("captured_at"))
    if captured_at is None or captured_at > evaluated_at:
        return "held"
    max_age = _observation_max_age(account, scoped)
    if evaluated_at - captured_at > max_age:
        return "stale"
    if not scoped and account.get("stale") is True:
        return "stale"
    return "current"


def _reset_passed(raw, evaluated_at):
    resets_at = _epoch(raw.get("resets_at")) if isinstance(raw, dict) else None
    return resets_at is not None and resets_at <= evaluated_at


def _window_projection(raw, captured_at, base_state, evaluated_at,
                       max_age=None):
    max_age = OBSERVATION_MAX_AGE if max_age is None else max_age
    resets_at = _epoch(raw.get("resets_at")) \
        if isinstance(raw, dict) else None
    observed_at = None
    used_percent = None
    valid_percent = False
    if isinstance(raw, dict):
        observed_at = _epoch(raw.get("observed_at", captured_at))
        used_percent = raw.get("used_percent")
        valid_percent = (_number(used_percent)
                         and 0 <= used_percent <= 100)
    if _reset_passed(raw, evaluated_at):
        # The window has started again since the reading: its figure says
        # nothing about the new window, so it is unknown, never 0 or 100.
        valid_percent = False
    last_left = 100.0 - float(used_percent) if valid_percent else None

    if not valid_percent or observed_at is None:
        state = "held"
    elif observed_at > evaluated_at:
        state = "held"
    elif base_state == "held":
        state = "held"
    elif base_state == "stale" \
            or evaluated_at - observed_at > max_age:
        state = "stale"
    elif used_percent >= 100:
        state = "limited"
    else:
        state = "current"

    return {
        "left_percent": last_left if state == "current" else None,
        "resets_at": resets_at,
        "observed_at": observed_at,
        "state": state,
        "last_observed_left_percent": (None if state == "current"
                                         else last_left),
    }


def _demote_windows(windows, state, keep=()):
    """Grey every window to ``state`` and park its number as last observed.

    ``keep`` names model scoped windows that are still current on their own
    age; nothing else may be kept.
    """
    for key, window in windows.items():
        if key in keep:
            continue
        if _number(window.get("left_percent")):
            window["last_observed_left_percent"] = window["left_percent"]
        window["left_percent"] = None
        window["state"] = state


def calculate_headline(accounts):
    """The glanceable metrics: fullest current 5h tank (legacy) plus the
    fleet's average battery per window.

    An average includes every LIVE reading: a current window contributes its
    left_percent and a limited window contributes 0 (an exhausted tank is an
    honest 0%, not a missing reading). Held and stale windows never count:
    unverified data must not move an average."""
    current = sum(1 for account in accounts
                  if account.get("state") == "current")
    candidates = []
    averages = {"5h": [], "7d": []}
    for account in accounts:
        windows = account.get("windows") or {}
        window = windows.get("5h") or {}
        value = window.get("left_percent")
        if (account.get("state") == "current"
                and window.get("state") == "current" and _number(value)):
            candidates.append(float(value))
        for key, pool in averages.items():
            entry = windows.get(key) or {}
            state = entry.get("state")
            left = entry.get("left_percent")
            if state == "current" and _number(left):
                pool.append(float(left))
            elif state == "limited":
                pool.append(0.0)
    def _avg(pool):
        return round(sum(pool) / len(pool), 1) if pool else None
    return {
        "current_accounts": current,
        "total_accounts": len(accounts),
        "fullest_5h_left_percent": max(candidates) if candidates else None,
        "avg_5h_left_percent": _avg(averages["5h"]),
        "avg_7d_left_percent": _avg(averages["7d"]),
    }


def project(snapshot, evaluated_at=None, force_noncurrent_reason=None):
    """Project a public usage snapshot to the ``headroom_widget@1`` contract."""
    evaluated_at = time.time() if evaluated_at is None else evaluated_at
    if not _number(evaluated_at):
        raise ValueError("evaluated_at must be a finite timestamp")
    freshness = _freshness(snapshot, evaluated_at, force_noncurrent_reason)
    raw_accounts = snapshot.get("accounts") \
        if isinstance(snapshot, dict) else None
    raw_accounts = raw_accounts if isinstance(raw_accounts, list) else []
    accounts = []
    for raw in raw_accounts:
        raw = raw if isinstance(raw, dict) else {}
        captured_at = _epoch(raw.get("captured_at"))
        base_state = _account_base_state(raw, freshness, evaluated_at)
        scoped_base_state = _account_base_state(raw, freshness, evaluated_at,
                                                scoped=True)
        raw_windows = raw.get("windows")
        raw_windows = raw_windows if isinstance(raw_windows, dict) else {}
        windows = {}
        for key in WINDOW_KEYS:
            raw_window = raw_windows.get(key)
            # The 5h window is optional only for codex, whose app-server may
            # report the weekly window alone: an absent 5h on a live codex
            # account is left out. A present but malformed 5h still projects
            # held, and for Claude a missing 5h projects held.
            if (key == "5h" and key not in raw_windows and base_state != "held"
                    and raw.get("provider") == "codex"):
                continue
            windows[key] = _window_projection(
                raw_window, captured_at, base_state, evaluated_at,
                max_age=_observation_max_age(raw))
        # model-scoped weekly windows (e.g. "scoped:Fable") ride along for
        # display with the same projection and demotion rules, but they never
        # drive the ACCOUNT state below: a scoped model cap does not block
        # the account's other models
        for key, raw_window in raw_windows.items():
            if isinstance(key, str) and key.startswith(SCOPED_PREFIX) \
                    and key not in windows:
                windows[key] = _window_projection(
                    raw_window, captured_at, scoped_base_state, evaluated_at,
                    max_age=SCOPED_OBSERVATION_MAX_AGE)
        # A window past its reset is unknown, but it says nothing against the
        # other windows, so it does not hold the row; a row with only such
        # windows knows nothing current and is held.
        passed = {key for key in windows
                  if key in WINDOW_KEYS and _reset_passed(
                      raw_windows.get(key), evaluated_at)}
        states = {window["state"] for key, window in windows.items()
                  if key in WINDOW_KEYS and key not in passed}
        if passed and not states:
            states = {"held"}
        if base_state == "held" or "held" in states:
            state = "held"
        elif base_state == "stale" or "stale" in states:
            state = "stale"
        elif "limited" in states:
            state = "limited"
        else:
            state = "current"
        if state in {"held", "stale"}:
            # A scoped pool still current on its own age survives the row's
            # demotion: an old 5h figure says nothing about a weekly pool.
            keep = tuple(key for key, window in windows.items()
                         if key.startswith(SCOPED_PREFIX)
                         and window["state"] in ("current", "limited"))
            _demote_windows(windows, state, keep=keep)
        row = {
            "name": raw.get("name") if isinstance(raw.get("name"), str)
            else "unknown",
            "provider": (raw.get("provider")
                         if isinstance(raw.get("provider"), str) else "unknown"),
            "state": state,
            "windows": windows,
        }
        accounts.append(row)
    result = {"schema": SCHEMA, "freshness": freshness,
              "accounts": accounts}
    result["headline"] = calculate_headline(accounts)
    return result


project_widget = project
headline = calculate_headline


def sanitize(value, limit=160):
    """Make field-derived text inert in a one-line SwiftBar label."""
    text = str(value if value is not None else "")
    text = "".join(" " if unicodedata.category(char) in ("Cc", "Cf") else char
                   for char in text)
    text = " ".join(text.split())
    # A pipe begins SwiftBar parameters.  Full-width replacements also ensure
    # hostile field text cannot spell an execution parameter such as `bash=`.
    text = text.replace("|", "¦").replace("=", "﹦")
    return text[:limit]


sanitize_swiftbar = sanitize


def _display_percent(value):
    if not _number(value):
        return "--"
    rounded = round(value, 1)
    return str(int(rounded)) if rounded.is_integer() else str(rounded)


def _reset_label(value):
    if not _number(value):
        return "reset unknown"
    try:
        stamp = datetime.datetime.fromtimestamp(
            value, datetime.timezone.utc).strftime("%Y-%m-%d %H:%MZ")
    except (OSError, OverflowError, ValueError):
        return "reset unknown"
    return "resets " + stamp


def _tone(value):
    # One ladder on every surface: 60 and up green, 25 to 59 yellow, under
    # 25 red. No number stays gray, never red.
    if not _number(value):
        return "gray"
    if value >= 60:
        return "green"
    if value >= 25:
        return "yellow"
    return "red"


def _dashboard_tone(value):
    # The same three steps as _tone; an unreadable value stays unknown.
    if not _number(value):
        return "unknown"
    if value >= 60:
        return "green"
    if value >= 25:
        return "yellow"
    return "red"


def _canonical_dashboard_href(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return None
    if (parsed.scheme != "http" or parsed.hostname not in
            {"127.0.0.1", "localhost"} or port is None
            or not 1 <= port <= 65535
            or parsed.username is not None or parsed.password is not None
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
        return None
    return "http://127.0.0.1:{}/".format(port)


def project_dashboard(snapshot, evaluated_at=None, force_noncurrent_reason=None):
    """Return the central projection plus inert tones used by dashboard DOM."""
    evaluated_at = time.time() if evaluated_at is None else evaluated_at
    result = project(snapshot, evaluated_at, force_noncurrent_reason)
    raw_accounts = snapshot.get("accounts") if isinstance(snapshot, dict) else []
    for index, account in enumerate(result["accounts"]):
        raw = raw_accounts[index] if index < len(raw_accounts) else {}
        raw = raw if isinstance(raw, dict) else {}
        raw_windows = raw.get("windows")
        raw_windows = raw_windows if isinstance(raw_windows, dict) else {}
        base_state = _account_base_state(raw, result["freshness"], evaluated_at)
        scoped_base_state = _account_base_state(
            raw, result["freshness"], evaluated_at, scoped=True)
        for key, raw_window in raw_windows.items():
            if not isinstance(key, str) or key in account["windows"]:
                continue
            scoped = key.startswith(SCOPED_PREFIX)
            window = _window_projection(
                raw_window, _epoch(raw.get("captured_at")),
                scoped_base_state if scoped else base_state, evaluated_at,
                max_age=_observation_max_age(raw, scoped))
            if account["state"] in {"held", "stale"} \
                    and not (scoped and window["state"] in ("current",
                                                            "limited")):
                _demote_windows({key: window}, account["state"])
            account["windows"][key] = window
        for window in account["windows"].values():
            if (account["state"] == "current"
                    and window["state"] == "current"):
                window["tone"] = _dashboard_tone(window["left_percent"])
            elif (account["state"] == "limited"
                  and window["state"] == "limited"):
                window["tone"] = "red"
            else:
                window["tone"] = "unknown"
    return result


def render_swiftbar(value, evaluated_at=None, force_noncurrent_reason=None,
                    dashboard_href=None, projection=None):
    """Render the one SwiftBar representation, including the offline one.

    `projection` lets a caller hand in a projection it has already built
    instead of projecting the snapshot again.
    """
    href = _canonical_dashboard_href(dashboard_href) or DASHBOARD_HREF
    if value is None:
        return "\n".join([
            TEXT_SCHEMA,
            "hr OFFLINE | color=gray",
            "---",
            "Headroom feed unavailable | color=gray",
            "Refresh | refresh=true",
            "Open dashboard | href=" + href,
            "",
        ])
    widget = (projection if isinstance(projection, dict)
              else project(value, evaluated_at, force_noncurrent_reason))
    summary = widget["headline"]
    avg5 = summary["avg_5h_left_percent"]
    avg7 = summary["avg_7d_left_percent"]
    shown = _display_percent(avg5)
    suffix = shown + "%" if shown != "--" else shown
    shown7 = _display_percent(avg7)
    suffix7 = shown7 + "%" if shown7 != "--" else shown7
    lines = [TEXT_SCHEMA,
             "hr {}/{} · {} | color={}".format(
                 summary["current_accounts"], summary["total_accounts"],
                 suffix, _tone(avg5)),
             "---",
             "Avg battery: 5h {} · 7d {} | color=gray".format(
                 suffix if shown != "--" else "unavailable",
                 suffix7 if shown7 != "--" else "unavailable")]
    for account in widget["accounts"]:
        name = sanitize(account.get("name"))
        provider = sanitize(account.get("provider"))
        state = account.get("state") \
            if account.get("state") in {"current", "limited", "stale", "held"} \
            else "held"
        label_state = state
        windows_map = account.get("windows") or {}
        # A codex row may carry only the weekly window: colour the row from
        # 7d when there is no 5h, so a current row reads green, not grey.
        primary = windows_map.get("5h") or windows_map.get("7d") or {}
        account_value = primary.get("left_percent")
        color = _tone(account_value) if state == "current" \
            else ("red" if state == "limited" else "gray")
        lines.append("{} · {} · {} | color={}".format(
            name, provider, label_state.upper(), color))
        for key in WINDOW_KEYS:
            # project() leaves out an absent codex 5h; skip it so there is no
            # empty "--5h" line.
            if key not in windows_map:
                continue
            window = windows_map.get(key) or {}
            window_state = window.get("state")
            current_value = window.get("left_percent")
            last_value = window.get("last_observed_left_percent")
            display = current_value if _number(current_value) else last_value
            percent = _display_percent(display)
            if percent != "--":
                percent += "% left"
            live = state == "current" and window_state == "current"
            limited = state == "limited" and window_state == "limited"
            label = percent if live else "{} ({})".format(
                percent, sanitize(window_state or "held"))
            lines.append("--{}: {} · {} | color={}".format(
                key, label, _reset_label(window.get("resets_at")),
                _tone(current_value) if live else ("red" if limited else "gray")))
    lines.extend(["---", "Refresh | refresh=true",
                  "Open dashboard | href=" + href])
    return "\n".join(lines) + "\n"
