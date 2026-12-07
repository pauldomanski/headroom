"""Account list: load, validate and save config.json.

Each account is a name, a provider and the config home its CLI already
uses. headroom reads the account's usage from there (see collect.py); it
never signs in, never changes the folder and never chooses between accounts.

Config shape (schema_version 1)::

    {
      "schema_version": 1,
      "dashboard": {"theme": "midnight", "title": "AI Usage",
                    "redact_emails": true, "port": 8377,
                    "token_stats": false,
                    "token_extra_roots": [
                      {"label": "server-cli", "provider": "claude",
                       "path": "/home/me/other-claude-home"}
                    ]},
      "accounts": [
        {"id": "3f62ad91b7c4", "name": "personal", "provider": "claude",
         "home": "/home/me/.claude"},
        {"id": "9a01cc35d2e8", "name": "codex", "provider": "codex",
         "home": "/home/me/.codex"}
      ]
    }

Configs written by headroom 0.2 may carry keys this version no longer uses
(``routing`` and, on accounts, ``reserved``, ``expected_email`` and others).
They still load: the keys are ignored, one plain line says so, and the next
save leaves them out.
"""
import contextlib
import hashlib
import os
import re
import sys
import uuid

from . import locks, paths

PROVIDERS = ("claude", "codex")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
ID_RE = re.compile(r"^[0-9a-f]{12,32}$")
VIRTUAL_ID_RE = re.compile(r"^x-[0-9a-f]{24}$")
DEFAULT_DASHBOARD = {
    "theme": "midnight",
    "title": "AI Usage",
    "redact_emails": True,
    "port": 8377,
    "token_stats": False,
}

# Keys from earlier versions that are read past, never acted on.
LEGACY_TOP_KEYS = ("routing",)
LEGACY_ACCOUNT_KEYS = (
    "reserved", "handoff_group", "shared_desktop", "pinned_usage_org",
    "expected_email", "status", "held", "pooled", "eligible", "rank",
    "cooldown", "cooldown_until",
)

#: Set to True to keep the legacy line quiet (the status line does).
QUIET_LEGACY = False
_LEGACY_SAID = []


class RegistryError(ValueError):
    pass


def expand(path):
    # realpath so two spellings of one folder (one via a symlink) compare
    # equal for storage and for the duplicate check
    return os.path.realpath(os.path.abspath(os.path.expanduser(path)))


def virtual_slot_id(label, provider, home):
    """The stable ID of an extra token root (not an account)."""
    identity = "\0".join((label, provider, expand(home)))
    return "x-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]


def _token_extra_root_entries(config):
    dashboard = config.get("dashboard")
    if not isinstance(dashboard, dict) \
            or "token_extra_roots" not in dashboard:
        return []
    entries = dashboard["token_extra_roots"]
    if not isinstance(entries, list):
        raise RegistryError("dashboard.token_extra_roots must be a list")
    labels = {account.get("name") for account in config.get("accounts", [])}
    roots = {expand(account["home"])
             for account in config.get("accounts", [])
             if isinstance(account, dict)
             and isinstance(account.get("home"), str)}
    derived_ids = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise RegistryError("dashboard.token_extra_roots entries must be objects")
        label = entry.get("label")
        if not isinstance(label, str) or not 1 <= len(label) <= 40 \
                or "@" in label:
            raise RegistryError(
                "token extra-root label must be 1-40 characters without @")
        if label in labels:
            raise RegistryError(f"token extra-root label duplicate: {label!r}")
        provider = entry.get("provider")
        if provider not in PROVIDERS:
            raise RegistryError(
                f"token extra-root {label}: provider must be one of {PROVIDERS}")
        home = entry.get("path")
        if isinstance(home, str):
            root = expand(home)
            if root in roots:
                raise RegistryError(
                    f"token extra-root {label}: canonical root already used")
            derived_id = virtual_slot_id(label, provider, root)
            if derived_id in derived_ids:
                raise RegistryError(
                    f"token extra-root {label}: duplicate derived id")
            roots.add(root)
            derived_ids.add(derived_id)
        labels.add(label)
    return entries


def validate(config):
    if not isinstance(config, dict) or config.get("schema_version") != 1:
        raise RegistryError("config.json missing or wrong schema_version (expected 1)")
    accounts = config.get("accounts")
    if not isinstance(accounts, list) or not accounts:
        raise RegistryError("config.json has no accounts; run `headroom connect`")
    names, homes, ids = set(), set(), set()
    for account in accounts:
        if not isinstance(account, dict):
            raise RegistryError("account entries must be objects")
        name = account.get("name")
        provider = account.get("provider")
        home = account.get("home")
        if not isinstance(name, str) or not name or name in names:
            raise RegistryError(f"account name missing/duplicate: {name!r}")
        if not NAME_RE.fullmatch(name):
            raise RegistryError(
                f"account name {name!r} invalid: lowercase letters, digits, "
                f"- and _ only (max 32 chars)")
        if provider not in PROVIDERS:
            raise RegistryError(f"account {name}: provider must be one of {PROVIDERS}")
        if not isinstance(home, str) or not home:
            raise RegistryError(f"account {name}: home missing")
        slot_id = account.get("id")
        if slot_id is not None:
            if not isinstance(slot_id, str) or not ID_RE.fullmatch(slot_id):
                raise RegistryError(
                    f"account {name}: id must be 12-32 lowercase hex characters")
            if slot_id in ids:
                raise RegistryError(f"account {name}: duplicate id {slot_id!r}")
            ids.add(slot_id)
        resolved = expand(home)
        if resolved in homes:
            raise RegistryError(
                f"account {name}: home {resolved} is already listed for "
                f"another account")
        names.add(name)
        homes.add(resolved)
    _token_extra_root_entries(config)
    return config


def legacy_keys(config):
    """The keys from earlier versions present in this config, sorted."""
    found = {key for key in LEGACY_TOP_KEYS if key in config}
    for account in config.get("accounts") or []:
        if isinstance(account, dict):
            found.update(key for key in LEGACY_ACCOUNT_KEYS if key in account)
    return sorted(found)


def _say_legacy_once(config):
    keys = legacy_keys(config)
    if keys and not QUIET_LEGACY and not _LEGACY_SAID:
        _LEGACY_SAID.append(True)
        try:
            print("headroom: config.json has settings this version no longer "
                  f"uses ({', '.join(keys)}); they are ignored.",
                  file=sys.stderr)
        except Exception:  # noqa: BLE001 a notice never breaks a command
            pass


def without_legacy(config):
    """A copy of the config without the keys earlier versions used."""
    clean = {key: value for key, value in config.items()
             if key not in LEGACY_TOP_KEYS}
    clean["accounts"] = [
        {key: value for key, value in account.items()
         if key not in LEGACY_ACCOUNT_KEYS} if isinstance(account, dict)
        else account
        for account in config.get("accounts") or []]
    return clean


def load():
    path = paths.config_path()
    if not os.path.exists(path):
        raise RegistryError(f"no config at {path}; run `headroom connect` "
                            "or `headroom setup` first")
    config = paths.load_json(path)
    if config is None:
        raise RegistryError(
            f"config at {path} exists but is unreadable or not valid JSON; "
            f"fix or delete it, then run `headroom setup`")
    validate(config)
    _say_legacy_once(config)
    return config


def is_configured():
    """True when a config with at least one account loads."""
    try:
        load()
        return True
    except RegistryError:
        return False


def accounts(config=None):
    config = load() if config is None else config
    result = []
    for account in config["accounts"]:
        row = {key: value for key, value in account.items()
               if key not in LEGACY_ACCOUNT_KEYS}
        row["home"] = expand(row["home"])
        result.append(row)
    return result


def token_extra_roots(config=None, include_status=False):
    """Usable extra token roots, shaped like accounts.

    A path can disappear after validation, so an unusable path is skipped
    and reported as partial instead of making the whole config unloadable.
    """
    config = load() if config is None else config
    result = []
    partial = False
    for entry in _token_extra_root_entries(config):
        path = entry.get("path")
        if not isinstance(path, str) or not os.path.isabs(path) \
                or not os.path.isdir(path):
            partial = True
            continue
        label = entry["label"]
        result.append({
            "id": virtual_slot_id(label, entry["provider"], path),
            "name": label,
            "provider": entry["provider"],
            "home": expand(path),
        })
    return (result, partial) if include_status else result


def token_accounts(config=None, include_status=False):
    """Accounts plus extra roots, for token scanning and feeds."""
    config = load() if config is None else config
    extra, partial = token_extra_roots(config, include_status=True)
    result = accounts(config) + extra
    return (result, partial) if include_status else result


def new_slot_id(config):
    """An ID not already present in this config."""
    existing = {account.get("id") for account in config.get("accounts", [])}
    while True:
        candidate = uuid.uuid4().hex
        if candidate not in existing:
            return candidate


def dashboard_settings(config=None):
    config = load() if config is None else config
    settings = dict(DEFAULT_DASHBOARD)
    settings.update(config.get("dashboard") or {})
    # a wrong typed port must never reach the socket bind as a string
    try:
        port = int(settings.get("port", 8377))
        settings["port"] = port if 1 <= port <= 65535 else 8377
    except (TypeError, ValueError):
        settings["port"] = 8377
    return settings


def token_stats_enabled(config=None):
    """True only for the explicit local token statistics opt in."""
    if os.environ.get("HEADROOM_TOKEN_STATS") == "1":
        return True
    try:
        config = load() if config is None else config
    except RegistryError:
        return False
    dashboard = (config or {}).get("dashboard")
    return isinstance(dashboard, dict) and dashboard.get("token_stats") is True


def save(config):
    config = without_legacy(config)
    validate(config)
    paths.write_json_atomic(paths.config_path(), config, mode=0o600)


@contextlib.contextmanager
def config_lock():
    lock_path = paths.config_path() + ".lock"
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    handle = open(lock_path, "a+")
    try:
        locks.exclusive(handle)
        yield
    finally:
        locks.unlock(handle)
        handle.close()


def mutate(fn):
    """Locked reload, change, validate and save. Raises RegistryError if the
    config does not exist or is corrupt (it never creates one), so writers
    running at the same time cannot lose each other's changes."""
    with config_lock():
        config = load()
        fn(config)
        save(config)
        return config


def remove_account(name):
    """Remove one account (never the last) and return its former entry."""
    removed = []

    def _remove(config):
        accounts = config["accounts"]
        match = next((account for account in accounts
                      if account.get("name") == name), None)
        if match is None:
            raise RegistryError(f"no account named {name!r}")
        if len(accounts) == 1:
            raise RegistryError("refusing to remove the only listed account")
        config["accounts"] = [account for account in accounts
                              if account.get("name") != name]
        removed.append(dict(match))

    mutate(_remove)
    return removed[0]


def backfill_ids():
    """Give every account an ID, against the latest locked config."""
    with config_lock():
        config = load()
        changed = False
        for entry in config["accounts"]:
            if not entry.get("id"):
                entry["id"] = new_slot_id(config)
                changed = True
        if changed:
            save(config)
        return accounts(config)
