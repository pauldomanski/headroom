# headroom

headroom (version 0.5.0) is a dashboard you run on your own machine. It shows how much of each Claude Code and Codex plan window is left: the 5 hour window, the weekly window and any model scoped weekly window, when each resets and how old the reading is. It only shows. You decide what to do, by hand, in Claude Code and Codex themselves.

Built by Paul Domanski, [Domanski.SI](https://domanski.si).

These pictures use the bundled demo data. There are five themes you can switch between on the page (Midnight, Minimal, Chrome, Paper and Terminal), with four shown below.

| Midnight | Minimal |
|---|---|
| ![midnight](marketing/hr-midnight.png) | ![minimal](marketing/hr-minimal.png) |

| Chrome | Terminal |
|---|---|
| ![chrome](marketing/hr-chrome.png) | ![terminal](marketing/hr-terminal.png) |

## What changed in 0.5

Earlier versions chose an account for you, started Claude Code and Codex on it and handed a live conversation over from a spent account to a fresh one.

In 0.5.0, automatic account choice and conversation handoff are gone, along with the launch commands and every read of a sign in or token that served them. Anthropic's [Claude Code legal page](https://code.claude.com/docs/en/legal-and-compliance) says developers may not "collect, store, or intermediate Claude.ai credentials or session tokens", and its [Usage Policy](https://www.anthropic.com/legal/aup) bars using several accounts to get round its guardrails or a ban. [OpenAI's terms](https://openai.com/policies/terms-of-use/) forbid getting round its rate limits. headroom now only shows what is left.

- `headroom ps` and `headroom ops-status` described the sessions headroom used to supervise, so they went too.
- Configs written by earlier versions still load. Keys this version no longer uses (`routing`, `reserved`, `expected_email` and similar) are ignored, one line says so and the next save leaves them out.

## What it needs

- macOS or Linux. Windows has only an experimental tray client.
- Python 3.9 or newer, standard library only. Nothing to pip install.
- Claude Code, Codex or both, installed and signed in by you. headroom never signs in for you.
- For Codex readings: the `codex` program on your `PATH` (or named in `HEADROOM_CODEX_BIN`).

## Install

```bash
git clone https://github.com/pauldomanski/headroom.git
cd headroom
bash install.sh
```

`install.sh` checks for Python 3.9 or newer, creates `~/.local/bin` if it is missing, marks `bin/headroom` executable and makes one symbolic link, `~/.local/bin/headroom`, pointing at `bin/headroom` in the cloned folder. It does nothing more. It refuses to replace a different file already there unless you pass `--force`. It starts nothing in the background and touches no file of Claude Code or Codex. If `~/.local/bin` is not on your `PATH`, it prints the line to add. `HEADROOM_BIN_DIR` links somewhere else. Without installing, `python3 -m headroom` from the cloned folder works in place of `headroom`.

To look before connecting anything, run `headroom serve --demo` and open `http://127.0.0.1:8377`. Press Ctrl-C to stop it.

## Connect an account

Run `headroom connect`. It asks for three things: the provider (`claude` or `codex`), a name and the config home that CLI already uses. Defaults are `~/.claude` (or `CLAUDE_CONFIG_DIR`) and `~/.codex` (or `CODEX_HOME`). headroom checks that the folder exists and records it in `~/.headroom/config.json`. It does not sign in, copy or change anything in that folder.

One line form:

```bash
headroom connect work --provider claude --home ~/.claude
```

If you keep more than one Claude Code config home, list each with its own name. `headroom setup` is a guided walk through that also asks how the dashboard should look.

## Add the status line (Claude Code)

Claude Code hands its status line command a JSON document. On plans that report limits, after the first answer of a session, it carries the 5 hour and weekly windows. headroom takes the Claude figures from there and nowhere else.

Add this to `settings.json` in each Claude Code config home you listed (by default `~/.claude/settings.json`; merge it with what is already there):

```json
{"statusLine": {"type": "command", "command": "headroom statusline"}}
```

Then use Claude Code once on that account. `headroom statusline` stores the reading, with its time, for the config home the session runs on, in headroom's own state folder, and prints a line such as `work · 5h 64% left · 7d 81% left`. If you already have a status line command, headroom's must be the one Claude Code runs for the reading to be stored.

Codex needs nothing extra: headroom asks the `codex` program itself.

## Open the dashboard

Run `headroom` (the same as `headroom serve`). Pass `--open` to open the browser, or `--port N` to pick another port. By default it serves `http://127.0.0.1:8377`, on this machine only. With no account listed yet, the page explains the first steps.

## What each surface shows

- **Dashboard**: one card per account with each window's percentage left, a meter, when it resets and how old the reading is, plus a summary row. Old readings are greyed with their age. The Stats tab shows history and, if turned on, token statistics.
- **Status line**: the current Claude account's 5h and 7d left, and the reading's age when it is a minute old or more.
- **`headroom status`**: a table of every account, what is left in 5h and 7d, when each resets, the reading's age and a note.
- **Compact widget**: available at `http://127.0.0.1:8377/widget`.
- **Integrations**: menu bar app (`integrations/menubar`, macOS, a Tauri app you build yourself), Übersicht widgets (`integrations/ubersicht`), SwiftBar plugin (`integrations/swiftbar`) and Windows tray (`experimental/windows`, experimental, not tested on a real Windows machine). See Widgets below.

All surfaces show the same snapshot, and none can start, stop or change anything in Claude Code or Codex.

### Reading the numbers

Numbers show what is left, never what is used. "No reading yet" means a Claude account whose status line has not stored a reading. "unknown" means the window's reset time has passed since the reading; it is never shown as empty or full. A Codex account may report only its weekly window; then its 5h shows a dash.

### History and token statistics

History keeps window percentages only, at most once a minute, for 30 days. Set `HEADROOM_HISTORY=0` to turn it off.

Token statistics are off by default. Set `"token_stats": true` in the `dashboard` part of `~/.headroom/config.json`, or set `HEADROOM_TOKEN_STATS=1`, to turn them on. They read the local session logs Claude Code and Codex keep in each listed config home and keep daily counts only: no message text, no email, no full paths.

## Widgets

The widgets are display only views of the same public feed. They keep stale,
unknown, limited and offline states visible and cannot select an account.

### Menu bar app and Übersicht (macOS)

See `integrations/menubar/README.md` (a Tauri app you build yourself) and
`integrations/ubersicht/README.md` (two desktop widgets). The menu bar app
shows the `/widget` page and reads `/widget.json` for its icon; the Übersicht
widgets read `/widget.json`. `HEADROOM_WIDGET_URL` sets another loopback
address, and its form depends on the widget: the menu bar app takes the page,
`http://127.0.0.1:8377/widget`; Übersicht and SwiftBar take the address alone,
`http://127.0.0.1:8377`. One `launchctl` value cannot serve both.

### SwiftBar on macOS

Install [SwiftBar](https://swiftbar.app/), make sure the installed `headroom`
is on SwiftBar's `PATH`, then copy the one minute plugin into SwiftBar's
plugin folder:

```bash
mkdir -p "$HOME/Library/Application Support/SwiftBar/Plugins"
cp integrations/swiftbar/headroom.1m.sh \
  "$HOME/Library/Application Support/SwiftBar/Plugins/headroom.1m.sh"
chmod +x "$HOME/Library/Application Support/SwiftBar/Plugins/headroom.1m.sh"
headroom serve
```

Local mode runs `headroom widget-feed --swiftbar`, which renders the last
published snapshot and never starts a collection. The menu shows the average
5h and 7d left plus both windows and reset times for every account. Its only
actions are Refresh and Open dashboard.

For a headroom server on another machine, keep the server bound to loopback
and forward it over SSH. This is the only supported remote pattern for live
widget feeds:

```bash
ssh -N -L 8377:127.0.0.1:8377 user@headroom-host
launchctl setenv HEADROOM_WIDGET_URL http://127.0.0.1:8377
```

This value is the one SwiftBar and Übersicht take, not the menu bar app.
Restart SwiftBar after setting the variable. Do not expose `headroom serve`
on a LAN, a public interface or a reverse proxy. It stays loopback-only,
validates the `Host` header, sends no CORS allowance, and marks all responses
`no-store` and `nosniff`. Remote plugin fetches have a three second timeout
and a 64 KB cap. The `headroom_widget_txt@1` first line is a version check,
not authentication; the plugin never evaluates, sources or executes fetched
bytes, and the server's menu text is sanitized so it holds no SwiftBar
execution parameters.

### Windows tray (EXPERIMENTAL)

The Windows tray client is EXPERIMENTAL, not stable or supported. Make the
server reachable on loopback (for example with the SSH tunnel above), keep
the four files under `experimental/windows/icons/`, and start it from the
repository folder with Windows PowerShell 5.1:

```powershell
powershell -ExecutionPolicy Bypass -File experimental/windows/headroom-tray.ps1
```

It shows green, amber, red and gray icons and offers Refresh and Open
dashboard; any failure becomes gray `OFFLINE`. It still needs a real
Windows 10/11 PowerShell 5.1 test run before the experimental label can go.

## What headroom reads, and what it never reads

headroom reads only:

- The JSON Claude Code pipes to `headroom statusline`.
- The answer of `codex app-server` to two questions, `account/rateLimits/read` and `account/read`, asked with `CODEX_HOME` set to the account's folder (headroom starts `codex app-server`, asks and ends it).
- The email in Claude Code's settings file `.claude.json` (its `oauthAccount` block, which holds no secret).
- With token statistics on, the local session logs.
- Its own files under `~/.headroom` (or `HEADROOM_DIR`).

headroom never reads sign in files (`.credentials.json`, `auth.json`), the macOS Keychain or any token. It never calls `api.anthropic.com`. Nothing in headroom starts `claude`, and it starts `codex` only for the one read above.

## What it sends

Nothing. headroom makes no network request of its own. The dashboard server listens on `127.0.0.1` only and refuses requests whose `Host` is not local. The `codex` program may itself contact OpenAI to answer; that is Codex's own traffic, under your own sign in.

## Honest limits

- Claude figures exist only after you use Claude Code, with the status line set, on that account; between uses the figure gets older. Use on the web, the desktop app or another machine shows up only with the next status line reading.
- Some plans do not report limits to the status line; those accounts stay at "no reading yet".
- Claude Code runs one status line command per config home.
- headroom cannot tell how much one more request will cost or predict when you will hit a limit. It shows the provider's own percentages.
- headroom does not know the plan of a Claude account; Codex reports its plan.
- `headroom serve` has no login: anyone with an account on the same machine can open the port. To see it from another machine, forward the port over SSH; never expose it on a network.

## Commands

| Command | Description |
|---|---|
| `headroom` | Open the local dashboard (same as `headroom serve`) |
| `headroom setup` | Guided first run, list accounts, pick a look |
| `headroom connect [name] [--provider claude\|codex] [--home PATH]` | List one account |
| `headroom remove <name> [--yes]` | Stop listing an account; its folder is kept |
| `headroom accounts` | The accounts you listed |
| `headroom collect` | Read every account now and print the table |
| `headroom status` | What is left in each window, as a table |
| `headroom statusline` | The Claude Code status line command |
| `headroom serve [--open] [--port N] [--demo]` | The dashboard on `127.0.0.1` |
| `headroom dashboard [--demo]` | Rebuild the static dashboard files |
| `headroom widget-feed --swiftbar` | The last snapshot as SwiftBar text |
| `headroom doctor` | What headroom sees on this machine |
| `headroom version` | The version |

## Files

Everything headroom writes lives in `~/.headroom` (`HEADROOM_DIR` moves it): `config.json` (accounts and dashboard settings, mode 0600), `state/claude-readings/`, `state/usage-private.json` (mode 0600), `state/public/` (the dashboard page and feed, with email addresses shortened to `p***@domain` unless `"redact_emails": false`), `state/history/` and, if on, `state/tokens/`.

## Removing headroom

Remove the `statusLine` entry from each Claude Code `settings.json`, then run:

```bash
rm ~/.local/bin/headroom
rm -r ~/.headroom
```

## More

- `docs/HOW-IT-WORKS.md`: the readings, the snapshot and the feed.
- `docs/KNOWN-LIMITS.md`: what headroom does not do.
- `SECURITY.md`
- `CONTRIBUTING.md`

## License

MIT. See `LICENSE`.
