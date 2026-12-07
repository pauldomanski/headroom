# Security

headroom shows how much of each plan window is left. It is built to touch as
little as possible.

## What headroom reads

- The JSON document Claude Code pipes to `headroom statusline`.
- The answer of `codex app-server` to `account/rateLimits/read` and
  `account/read`, which headroom asks with `CODEX_HOME` set to the account's
  folder, then ends the process.
- The `emailAddress` in the `oauthAccount` block of Claude Code's settings
  file `.claude.json`, which holds no secret.
- With token statistics turned on, the Claude Code and Codex session logs in
  the listed config homes (numbers only are kept).
- Its own files under `~/.headroom` (or `HEADROOM_DIR`).

headroom never reads sign in files such as `.credentials.json` or
`auth.json`, never reads the macOS Keychain or any token, and never calls
`api.anthropic.com` or any other address for usage or identity. It never
signs in, renews a sign in, or copies one.

## What headroom writes

Only under `~/.headroom`: the config and private snapshot (0600), the Claude
readings (0600), the public projection for the page (0644), history and
token statistics. It writes nothing in a Claude Code or Codex config home.

## What headroom sends

Nothing. The dashboard server binds 127.0.0.1, checks the `Host` header
against DNS rebinding, sends no CORS allowance, and marks every response
`no-store` and `nosniff` with a strict content security policy. The public
feed carries a fixed list of fields; raw error text is replaced with a
generic note and email addresses are shortened by default. The `codex`
program may contact OpenAI to answer headroom's question; that is Codex's own
traffic under your own sign in.

## Processes

headroom starts one program: `codex app-server`, for the Codex read. It never
starts `claude`. `headroom serve --open` asks your system to open the page in
your browser.

## Reporting a vulnerability

Open a private security advisory on the GitHub repository. Please do not file
public issues for anything that could expose a person's data.
