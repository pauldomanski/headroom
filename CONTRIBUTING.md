# Contributing

headroom is small, dependency free and standard library only. Please keep it
that way.

## Ground rules

- **No runtime dependencies.** Python 3.9+ standard library only.
- **Show, never act.** headroom does not choose accounts, start Claude Code
  or Codex, or change their files. The only program it starts is
  `codex app-server`, for the Codex read.
- **No sign ins, no network.** Do not read sign in files, tokens or a
  password store, and do not call any address. `tests/test_collect.py` and
  `tests/test_repo_words.py` check this.
- **Never widen the public feed.** `collect.public_snapshot()` keeps a fixed
  list of fields. Do not add raw provider strings, paths or identity data.
- **Unknown stays unknown.** When a figure is missing, old or past its reset,
  show that; never show it as empty or full.
- Plain words in comments; say what the code does, not its history.

## Running the tests

```bash
python3 -m unittest discover -s tests
```

Plain `unittest`, no network. Every test uses invented homes in a temporary
folder. Every file in `tests/` starts with this, after its imports and before
it touches `headroom` or `os.environ`:

```python
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tests  # noqa: E402,F401 hermetic bootstrap; see tests/__init__.py
```

That import points `HEADROOM_DIR` and `HOME` at a temporary folder and
removes `CLAUDE_CONFIG_DIR` and `CODEX_HOME`, so no test can read a real
account. `tests/test_ambient_channels.py` fails by name on any file without it.

## Handy while developing

```bash
headroom serve --demo     # the dashboard on bundled sample data
headroom doctor           # what headroom sees on this machine
python3 -m compileall -q headroom
```
