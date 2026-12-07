# How headroom works

headroom has three parts: the readings, the snapshot, and the surfaces that
show it. It never chooses an account and never starts Claude Code for you.

## 1. The readings

### Claude: from the status line

Claude Code runs the configured status line command and writes a JSON
document to its standard input. On plans that report limits, after the first
answer of a session, the document carries:

```json
"rate_limits": {
  "five_hour": {"used_percentage": 36.0, "resets_at": 1764900000},
  "seven_day": {"used_percentage": 19.0, "resets_at": 1765400000}
}
```

`headroom statusline` (headroom/statusline.py, headroom/readings.py):

- works out the config home of the session: `CLAUDE_CONFIG_DIR`, or
  `~/.claude` when it is unset;
- keeps each well formed window: `five_hour` becomes `5h`, `seven_day`
  becomes `7d`, and a `seven_day_<model>` window becomes `scoped:<Model>`.
  A missing object, a missing window, extra windows and malformed values are
  all tolerated; only well formed windows are kept. A percentage must be a
  number from 0 to 100; `resets_at` is epoch seconds (a millisecond value is
  converted);
- writes `{"schema", "home", "captured_at", "windows"}` to
  `state/claude-readings/<digest of the home>.json` by writing a temporary
  file and renaming it, so a reader never sees half a file;
- prints its line. Without `rate_limits` it writes nothing, so an older
  record keeps its value.

### Codex: from the codex program

For each Codex account the collector (headroom/collect.py) starts
`codex app-server` with `CODEX_HOME` set to the account's folder and asks
two JSON-RPC questions over standard input and output:
`account/rateLimits/read` and `account/read`. It waits up to 25 seconds
(`HEADROOM_CODEX_APPSERVER_TIMEOUT`), then ends the process. Windows are
placed by their real length (300 minutes is `5h`, 10080 is `7d`); a window
Codex leaves out is left out, never shown as 0%. Other buckets in
`rateLimitsByLimitId` become `scoped:<Name>` rows. `OPENAI_API_KEY`,
`OPENAI_BASE_URL` and `CODEX_API_KEY` are removed from the environment of
that process so it answers for the sign in kept in the account's folder.

### The email shown

For Claude, the `emailAddress` in the `oauthAccount` block of Claude Code's
settings file `.claude.json` (inside the config home, or one level up for
the default `~/.claude`). For Codex, the email in the app-server's account
answer. If neither gives one, the card shows the name you typed.

## 2. The snapshot

`headroom collect`, `headroom status` and the dashboard server call
`collect.run_collect()`, which, under a lock so two collectors never overlap:

1. loads `config.json`;
2. builds one row per account:
   - Claude with a record: `ok`, `captured_at` from the record, the windows,
     and `stale` when the record is older than 30 minutes
     (`HEADROOM_OBSERVATION_MAX_AGE`). A window whose `resets_at` has passed
     gets `used_percent: null` and `reset_passed: true`;
   - Claude without a record: `ok: false`, `error_code: no_reading_yet` and a
     note saying to add the status line and use Claude Code once (or
     `home_missing` if the folder is gone);
   - Codex: the app-server answer. If the read fails and the previous
     snapshot had a reading, that reading is kept with its own time,
     `stale: true`, and a note giving the reason; otherwise `ok: false` with
     the reason;
3. writes `state/usage-private.json` (0600), then the public projection
   `state/public/usage.json` (0644). The projection keeps a fixed list of
   fields, replaces any raw error text with a generic note, and shortens
   email addresses unless `redact_emails` is false;
4. appends the public snapshot to the history file.

## 3. The surfaces

`headroom serve` (headroom/dashboard.py) listens on 127.0.0.1 only, checks
the `Host` header, and sends `no-store`, `nosniff` and a strict content
security policy on every response.

- `/` and `/widget`: the page (dashboard/template.html), five themes;
- `/usage.json`: the public snapshot plus a display projection;
- `/widget.json`: the `headroom_widget@1` projection used by the menu bar
  app and the Übersicht widgets;
- `/widget.txt`: SwiftBar text;
- `/history.json`: the history series for the Stats tab.

A request for a feed collects again when the snapshot is over five minutes
old (`HEADROOM_SERVE_MAX_AGE`); a failing collector backs off from 5 seconds
to 5 minutes before trying again. With no account listed, `/` serves a first
use page and the feeds answer 503.

### The display projection (headroom/widget.py)

Each window gets a state:

- `current`: a valid percentage, observed within its age limit (30 minutes
  for Codex; one hour plus the five minute serve cache for every window on
  a Claude row and for scoped windows), in a snapshot under 15 minutes old;
- `limited`: current and at 100% used;
- `stale`: older than its age limit; the figure moves to
  `last_observed_left_percent` and is shown greyed with its age;
- `held`: no usable figure, including a window whose reset time has passed
  (unknown, with no figure at all).

The row takes the worst of its 5h and 7d states; a window past its reset
does not count against the others. Scoped windows never set the row's state.
The same projection feeds the page, the widget JSON and the SwiftBar text,
so they agree.

## Files

```
~/.headroom/
  config.json                 accounts and dashboard settings (0600)
  state/claude-readings/      status line records (0600)
  state/usage-private.json    last full snapshot (0600)
  state/public/               index.html and usage.json for the page
  state/history/              window percentages over time
  state/tokens/               token statistics, only when turned on
```
