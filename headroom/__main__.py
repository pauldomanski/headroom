"""headroom: see how much of each Claude Code and Codex plan window is left.

usage:
  headroom                          open the local dashboard (same as serve)
  headroom setup                    first run: list your accounts, pick a style
  headroom connect [name] [--provider claude|codex] [--home PATH]
                                    list one account: a name, its provider and
                                    the config home its CLI already uses
  headroom remove <name> [--yes]    stop listing an account (its folder is kept)
  headroom accounts                 the accounts you listed
  headroom collect                  read every account now and print the table
  headroom status                   what is left in each window, as a table
  headroom statusline               Claude Code status line command (stores the
                                    Claude reading and prints what is left)
  headroom serve [--open] [--port N] [--demo]
                                    the local dashboard on 127.0.0.1
  headroom dashboard [--demo]       (re)build the static dashboard files
  headroom widget-feed --swiftbar   the last snapshot as SwiftBar text
  headroom doctor                   environment and config check
  headroom version                  print the version

Try it with no accounts:  headroom serve --demo   (bundled sample data)
"""
import sys

from . import __version__, registry


def main(argv=None):
    try:
        return _dispatch(sys.argv[1:] if argv is None else argv)
    except registry.RegistryError as error:
        print(f"headroom: {error}", file=sys.stderr)
        return 1
    except ValueError as error:
        # e.g. a relative HEADROOM_DIR: a config problem, not a crash
        print(f"headroom: {error}", file=sys.stderr)
        return 1
    except RuntimeError as error:
        print(f"headroom: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print()
        return 130
    except EOFError:
        print("\nheadroom: this command needs an interactive terminal "
              "(no input available on stdin).", file=sys.stderr)
        return 1


def _serve(args):
    from . import dashboard
    port = None
    if "--port" in args:
        try:
            port = int(args[args.index("--port") + 1])
            if not 1 <= port <= 65535:
                raise ValueError
        except (IndexError, ValueError):
            print("usage: headroom serve [--open] [--port 1-65535] [--demo]",
                  file=sys.stderr)
            return 2
    return dashboard.serve(open_browser="--open" in args, port=port,
                           demo="--demo" in args) or 0


def _dispatch(argv):
    if not argv:
        return _serve([])
    command, args = argv[0], argv[1:]
    if command in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if command in ("-V", "--version", "version"):
        print(f"headroom {__version__}")
        return 0
    if command == "setup":
        from . import wizard
        return wizard.run_setup()
    if command == "connect":
        from . import connect
        return connect.cmd_connect(args)
    if command == "remove":
        from . import collect
        return collect.cmd_remove(args)
    if command == "collect":
        from . import collect
        collect.run_collect()
        collect._trigger_token_scan(synchronous=True)
        return 0
    if command == "status":
        from . import collect
        return collect.cmd_status(args)
    if command == "dashboard":
        from . import collect, dashboard, paths
        if "--demo" in args:
            out = dashboard.build_demo()
            print(f"demo dashboard built: {out}/index.html")
            return 0
        # Re-derive the public feed from the private snapshot with the
        # current redaction setting, under the collection lock so a remove
        # cannot race this republication.
        with collect.collection_lock():
            private = paths.load_json(paths.private_snapshot_path())
            if private:
                settings = registry.dashboard_settings()
                paths.write_json_atomic(
                    paths.public_snapshot_path(),
                    collect.public_snapshot(
                        private, settings.get("redact_emails", True)),
                    mode=0o644)
            dashboard.build(snapshot_file=paths.public_snapshot_path())
        return 0
    if command == "serve":
        return _serve(args)
    if command == "widget-feed":
        if args != ["--swiftbar"]:
            print("usage: headroom widget-feed --swiftbar", file=sys.stderr)
            return 2
        from . import paths, widget
        snapshot = paths.load_json(paths.public_snapshot_path())
        try:
            output = widget.render_swiftbar(snapshot)
        except Exception:  # noqa: BLE001 a display feed must fail closed
            output = widget.render_swiftbar(None)
        print(output, end="")
        return 0
    if command == "statusline":
        from . import statusline
        return statusline.main()
    if command == "doctor":
        return _doctor()
    if command == "accounts":
        for account in registry.accounts():
            print(f"  {account['name']:<16} {account['provider']:<7} "
                  f"{account['home']}")
        return 0
    print(f"unknown command: {command}\n", file=sys.stderr)
    print(__doc__)
    return 2


def _doctor():
    import os
    import platform
    import shutil
    import time

    from . import paths, readings
    print(f"headroom {__version__}")
    print(f"python     {platform.python_version()} ({platform.system()})")
    try:
        print(f"HEADROOM_DIR {paths.base_dir()}")
    except ValueError as error:
        print(f"HEADROOM_DIR INVALID: {error}")
    for cli in ("claude", "codex"):
        found = shutil.which(cli)
        print(f"{cli:<10} {found or 'not found on PATH'}")
    try:
        accounts = registry.accounts()
    except registry.RegistryError as error:
        print(f"accounts   none ({error})")
        accounts = []
    for account in accounts:
        folder = "ok" if os.path.isdir(account["home"]) else "MISSING"
        line = f"  {account['name']:<16} {account['provider']:<7} folder {folder}"
        if account["provider"] == "claude":
            record = readings.load_reading(account["home"])
            line += ("  status line reading: none yet" if record is None
                     else "  status line reading: %ds old"
                     % int(time.time() - record["captured_at"]))
        print(line)
    snap = paths.load_json(paths.private_snapshot_path())
    if snap and snap.get("generated"):
        age = int(time.time() - snap["generated"])
        print(f"snapshot   {age}s old, {len(snap.get('accounts', []))} accounts")
    else:
        print("snapshot   none yet (run `headroom collect`)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
