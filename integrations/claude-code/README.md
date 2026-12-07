# Claude Code integration: the status line

headroom takes its Claude figures from the JSON document Claude Code hands to
its status line command. Adding the status line is the one step that makes a
Claude account readable.

## Add it

In the `settings.json` of each Claude Code config home you listed with
`headroom connect` (by default `~/.claude/settings.json`; for another home,
`<that home>/settings.json`), add or merge:

```json
{"statusLine": {"type": "command", "command": "headroom statusline"}}
```

`headroom` must be on the `PATH` Claude Code sees. If it is not, give the
full path to the installed link, for example `~/.local/bin/headroom statusline`.

## What it does

Each time Claude Code redraws the status line it runs the command with a
JSON document on standard input. When the document carries a `rate_limits`
object (some plans, after the first answer of a session), `headroom
statusline`:

1. takes `five_hour` and `seven_day` (and any `seven_day_<model>` window),
   each with `used_percentage` and `resets_at`;
2. writes them, with the time, to `~/.headroom/state/claude-readings/` for
   the config home the session runs on (`CLAUDE_CONFIG_DIR`, or `~/.claude`
   when it is unset), atomically;
3. prints one line, for example `work · 5h 64% left · 7d 81% left`.

Without `rate_limits` nothing is written and the line says so, or shows the
last stored reading with its age. The command never fails a redraw: on any
error it still prints a line and exits 0.

It does not read Claude Code's sign in, does not collect, and sends nothing.

## Only one status line

Claude Code runs one status line command per config home. If you already use
another, headroom's has to be the one that runs for readings to be stored.
