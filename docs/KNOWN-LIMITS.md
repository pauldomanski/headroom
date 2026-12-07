# Known limits

headroom shows what the providers report through their own programs. These
are the things it does not, or cannot, do.

## It does not act

headroom does not choose an account, start Claude Code or Codex, switch the
config home another program uses, or move a conversation. Nothing in headroom
starts `claude`; it starts `codex` only to ask `codex app-server` for one
reading and then ends it. If you want to work on another account, you do that
yourself, in Claude Code or Codex.

## Claude readings come only from the status line

- A Claude account has figures only after Claude Code ran headroom's status
  line on that config home and the document carried `rate_limits`. Some plans
  do not report it; those accounts stay at "no reading yet".
- The reading is as old as your last use of Claude Code on that account. Use
  on claude.ai, the desktop app, another machine or another status line
  command is not seen until the next reading arrives.
- Claude Code runs one status line command per config home. If you need a
  different one, headroom cannot read that home.
- A window whose reset time has passed reads as unknown until a new reading
  arrives.
- The plan of a Claude account is not shown: the status line document does
  not carry it.

## Codex readings need the codex program

- `codex` must be on the `PATH` of the process that collects (the dashboard
  server, `headroom collect` or `headroom status`), or named in
  `HEADROOM_CODEX_BIN`. An older Codex without `app-server` gives no reading.
- When a read fails, the last reading stays on the page with its age and a
  note.
- Codex may report only the weekly window; then there is no 5h figure.

## The account list is yours to keep right

headroom records the name, provider and folder you give it and checks only
that the folder exists. It does not check which sign in is in the folder. Two
accounts may not share one folder.

## Token statistics are local

They count only session logs on this machine, in the listed config homes and
any extra roots. Usage elsewhere does not appear.

## Security of the local server

`headroom serve` has no login. It listens on 127.0.0.1 and refuses requests
whose `Host` is not local, which stops other web pages from reading it, but
anyone with an account on the same machine can open the port. To see the
dashboard from another machine, forward the port over SSH; do not expose it
on a network.

## Platforms

macOS and Linux are the supported platforms. The Windows tray client in
`experimental/windows` has not been tested on a real Windows machine.
