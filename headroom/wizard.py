"""First run setup: list your accounts and choose how the dashboard looks.

The wizard:

1. offers the default Claude Code and Codex config homes it finds,
2. lets you list more accounts (a name, a provider, a config home),
3. asks how the dashboard should look (theme, title, email privacy, port),
4. saves, tells you the status line line to add, reads once and builds
   the dashboard.

It never signs in and never changes a Claude Code or Codex file.
"""
import os
import sys

from . import collect as collector
from . import connect, dashboard, paths, registry

THEMES = [
    ("midnight", "Midnight: dark control room, glowing meters"),
    ("minimal", "Minimal: white space, hairlines, quiet type"),
    ("chrome", "Chrome: brushed metal and glossy gauges"),
    ("paper", "Paper: warm parchment ledger with battery cells"),
    ("terminal", "Terminal: green on black CRT"),
]


def ask(question, default=None):
    suffix = f" [{default}]" if default is not None else ""
    answer = input(f"{question}{suffix}: ").strip()
    return answer or (default if default is not None else "")


def ask_yes_no(question, default=True):
    suffix = "[Y/n]" if default else "[y/N]"
    answer = input(f"{question} {suffix}: ").strip().lower()
    if not answer:
        return default
    return answer in ("y", "yes")


def _free_name(config, provider):
    taken = {account["name"] for account in config["accounts"]}
    if provider not in taken:
        return provider
    return next(candidate for candidate in
                (f"{provider}-{index}" for index in range(2, 100))
                if candidate not in taken)


def run_setup():
    print("headroom setup")
    print("=" * 40)
    config_file = paths.config_path()
    if os.path.exists(config_file):
        if not ask_yes_no(f"{config_file} already exists. Reconfigure?", False):
            print("keeping the existing config. `headroom connect` lists more "
                  "accounts.")
            return 0
        config = paths.load_json(config_file)
        if config is None:
            if not ask_yes_no("that config is unreadable. Start over and "
                              "OVERWRITE it?", False):
                print("left the existing config untouched; fix or delete it, "
                      "then run setup again.")
                return 1
            backup = config_file + ".corrupt.bak"
            try:
                os.replace(config_file, backup)
                print(f"kept a copy of the unreadable config at {backup}")
            except OSError as error:
                print(f"could not keep a copy of the unreadable config "
                      f"({error}); stopping rather than risk losing it.")
                return 1
            config = {}
        config = registry.without_legacy(config)
        config.setdefault("schema_version", 1)
        config.setdefault("accounts", [])
        config.setdefault("dashboard", dict(registry.DEFAULT_DASHBOARD))
    else:
        config = {"schema_version": 1,
                  "dashboard": dict(registry.DEFAULT_DASHBOARD),
                  "accounts": []}

    # 1. the default folders that already exist
    print("\nLooking for Claude Code and Codex config homes on this machine...")
    listed = {registry.expand(account["home"]) for account in config["accounts"]}
    found = [item for item in connect.detect_existing()
             if registry.expand(item["home"]) not in listed]
    if found:
        for item in found:
            label = item["provider"]
            email = (collector.claude_email(item["home"])
                     if label == "claude" else None)
            print(f"\n  found: {label} config home {item['home']}"
                  + (f" ({email})" if email else ""))
            if ask_yes_no("  list it?", True):
                name = ask("  name", _free_name(config, label))
                connect.connect(config, name, label, item["home"])
    else:
        print("  none found in the default places.")

    # 2. more accounts, each with its own config home
    while ask_yes_no("\nList another account? You need the config home its "
                     "CLI already uses", False):
        provider = connect.prompt_choice("Provider?", list(registry.PROVIDERS))
        name = ask("Name", _free_name(config, provider))
        home = ask("Config home (the folder its CLI uses)",
                   connect.default_home(provider))
        connect.connect(config, name, provider, home)

    if not config["accounts"]:
        print("\nNo accounts listed, so there is nothing to show yet. "
              "Run `headroom setup` or `headroom connect` when ready.")
        return 1

    # 3. how it looks
    print("\nHow should the dashboard look?")
    theme = connect.prompt_choice(
        "Pick a theme (you can switch on the dashboard later):",
        [label for _, label in THEMES])
    theme = THEMES[[label for _, label in THEMES].index(theme)][0]
    title = ask("Dashboard title", config["dashboard"].get("title", "AI Usage"))
    redact = ask_yes_no(
        "Hide most of each email address on the dashboard (p***@domain)? "
        "Recommended if you share screenshots", True)
    port = ask("Local dashboard port", str(config["dashboard"].get("port", 8377)))
    port = int(port) if port.isdigit() and 1 <= int(port) <= 65535 else 8377
    config["dashboard"].update({"theme": theme, "title": title,
                                "redact_emails": redact, "port": port})
    registry.save(config)
    print(f"\nSaved {paths.config_path()}")

    # 4. first read and the dashboard files
    print("\nReading every listed account...")
    try:
        collector.run_collect()
    except Exception as error:  # noqa: BLE001 setup finishes with guidance
        print(f"the first read hit a problem: {error}", file=sys.stderr)
        print("you can try again any time with `headroom collect`")
    dashboard.build()
    print("\nDone. Next steps:")
    if any(account["provider"] == "claude" for account in config["accounts"]):
        print("  add the status line to each Claude config home's "
              "settings.json:")
        print(f"    {connect.STATUSLINE_SETTING}")
    print("  headroom serve --open     the dashboard in your browser")
    print("  headroom status           what is left, as a table")
    return 0
