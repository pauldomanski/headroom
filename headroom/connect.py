"""List an account: a name, its provider and the config home it already uses.

headroom does not sign in, renew or copy a login. The person signs in with
Claude Code or Codex themselves; connecting only records where that CLI
keeps its config, after checking the folder exists.
"""
import os
import sys

from . import paths, readings, registry

DEFAULT_HOMES = {"claude": "~/.claude", "codex": "~/.codex"}
HOME_VARIABLES = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}
STATUSLINE_SETTING = ('{"statusLine": {"type": "command", '
                      '"command": "headroom statusline"}}')


def default_home(provider, environ=None):
    """The folder the provider's CLI uses when nothing else is said."""
    environ = os.environ if environ is None else environ
    return os.path.expanduser(environ.get(HOME_VARIABLES[provider])
                              or DEFAULT_HOMES[provider])


def detect_existing():
    """Default config homes that exist on this machine (folders only)."""
    found = []
    for provider in registry.PROVIDERS:
        home = default_home(provider)
        if os.path.isdir(home):
            found.append({"provider": provider, "home": home})
    return found


def check_home(provider, home):
    """None when the folder is usable, else a plain sentence saying why."""
    if not os.path.isdir(home):
        cli = "claude" if provider == "claude" else "codex"
        return (f"folder not found: {home}. Point at the config home your "
                f"`{cli}` already uses (sign in with `{cli}` first if you "
                f"have not).")
    return None


def add_account(config, name, provider, home):
    """Record the account and return its entry (with a fresh ID)."""
    entry = {"name": name, "provider": provider, "home": registry.expand(home)}

    def _append(cfg):
        if not any(a.get("name") == name for a in cfg.get("accounts", [])):
            entry["id"] = registry.new_slot_id(cfg)
            cfg.setdefault("accounts", []).append(dict(entry))

    if os.path.exists(paths.config_path()):
        # locked reload and append, so a concurrent writer is not lost
        registry.mutate(_append)
        if not any(a.get("name") == name for a in config.get("accounts", [])):
            config.setdefault("accounts", []).append(entry)
    else:
        entry["id"] = registry.new_slot_id(config)
        config.setdefault("accounts", []).append(entry)
        registry.save(config)
    return entry


def next_steps(provider, home):
    """What the person does next, by hand, in plain lines."""
    if provider == "claude":
        settings = os.path.join(home, "settings.json")
        lines = [
            "Next, so headroom can see this account's limits:",
            f"  1. add this to {settings} (merge it with what is there):",
            f"       {STATUSLINE_SETTING}",
            "  2. use Claude Code once on this account; the reading arrives "
            "with its first answer.",
        ]
        if readings.load_reading(home) is not None:
            lines = ["A status line reading for this folder is already here."]
        return lines
    return ["headroom reads this account by asking `codex app-server`; "
            "make sure `codex` is on your PATH."]


def connect(config, name, provider, home, quiet=False):
    """Validate and record one account; return the entry or None."""
    if not registry.NAME_RE.fullmatch(name or ""):
        print(f"name {name!r} invalid: lowercase letters, digits, - and _ "
              f"only (max 32 chars)", file=sys.stderr)
        return None
    if any(a.get("name") == name for a in config.get("accounts", [])):
        print(f"an account named '{name}' is already listed", file=sys.stderr)
        return None
    home = os.path.expanduser(home)
    problem = check_home(provider, home)
    if problem:
        print(problem, file=sys.stderr)
        return None
    resolved = registry.expand(home)
    for account in config.get("accounts", []):
        if registry.expand(account.get("home") or "") == resolved:
            print(f"{resolved} is already listed as '{account.get('name')}'",
                  file=sys.stderr)
            return None
    entry = add_account(config, name, provider, home)
    if not quiet:
        print(f"listed: {name} ({provider}, {entry['home']})")
        for line in next_steps(provider, entry["home"]):
            print(line)
    return entry


def cmd_connect(args):
    """CLI: `headroom connect [name] [--provider claude|codex] [--home PATH]`."""
    try:
        config = registry.load()
    except registry.RegistryError:
        if os.path.exists(paths.config_path()):
            # a corrupt config is repaired by hand, never silently replaced
            print(f"headroom: {paths.config_path()} exists but is unreadable; "
                  f"fix or delete it before connecting", file=sys.stderr)
            return 1
        config = {"schema_version": 1,
                  "dashboard": dict(registry.DEFAULT_DASHBOARD),
                  "accounts": []}
    name = provider = home = None
    rest = list(args)
    while rest:
        arg = rest.pop(0)
        if arg == "--provider" and rest:
            provider = rest.pop(0)
        elif arg == "--home" and rest:
            home = rest.pop(0)
        elif arg.startswith("-"):
            print("usage: headroom connect [name] [--provider claude|codex] "
                  "[--home PATH]", file=sys.stderr)
            return 2
        elif name is None:
            name = arg
    if provider not in registry.PROVIDERS:
        provider = prompt_choice("Which provider is this account for?",
                                 list(registry.PROVIDERS))
    if name is None:
        taken = {account["name"] for account in config.get("accounts", [])}
        default = provider if provider not in taken else next(
            candidate for candidate in
            (f"{provider}-{index}" for index in range(2, 100))
            if candidate not in taken)
        name = input(f"Name for this account [{default}]: ").strip() or default
    if home is None:
        suggested = default_home(provider)
        home = input(f"Config home its CLI uses [{suggested}]: ").strip() \
            or suggested
    return 0 if connect(config, name, provider, home) else 1


def prompt_choice(question, options, default_index=0):
    print(question)
    for index, option in enumerate(options, 1):
        marker = " (default)" if index - 1 == default_index else ""
        print(f"  {index}. {option}{marker}")
    while True:
        raw = input("> ").strip()
        if not raw:
            return options[default_index]
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return options[int(raw) - 1]
        if raw in options:
            return raw
        print("pick a number from the list")
