#!/usr/bin/env bash
# headroom installer. It does four things and nothing else:
#   1. checks that python3 is 3.9 or newer;
#   2. creates the link folder (~/.local/bin, or HEADROOM_BIN_DIR) if missing;
#   3. marks bin/headroom in this folder executable;
#   4. links <link folder>/headroom to bin/headroom.
# It starts nothing, installs no package, and touches no file of Claude Code
# or Codex.

# This script uses bash features (BASH_SOURCE); refuse to run under sh/dash.
if [ -z "${BASH_VERSION:-}" ]; then
  echo "please run with bash:  bash install.sh" >&2
  exit 1
fi
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if ! command -v python3 >/dev/null 2>&1; then
  echo "headroom needs python3 (3.9+) on PATH" >&2
  exit 1
fi
python3 - <<'PY'
import sys
if sys.version_info < (3, 9):
    raise SystemExit(f"headroom needs Python 3.9+, found {sys.version.split()[0]}")
PY

TARGET_DIR="${HEADROOM_BIN_DIR:-$HOME/.local/bin}"
mkdir -p "$TARGET_DIR"
TARGET="$TARGET_DIR/headroom"
if [ -e "$TARGET" ] && [ "$(readlink "$TARGET" 2>/dev/null)" != "$REPO/bin/headroom" ] \
    && [ "${1:-}" != "--force" ]; then
  echo "refusing to overwrite existing $TARGET (re-run with --force)" >&2
  exit 1
fi
chmod +x "$REPO/bin/headroom"
ln -sf "$REPO/bin/headroom" "$TARGET"

echo "installed: $TARGET -> $REPO/bin/headroom"
case ":$PATH:" in
  *":$TARGET_DIR:"*) ;;
  *) echo "NOTE: $TARGET_DIR is not on your PATH; add this to your shell rc:"
     echo "  export PATH=\"$TARGET_DIR:\$PATH\"" ;;
esac
echo
echo "next: headroom connect   (then add the status line, see README.md)"
echo "      headroom serve --demo   to look first"
