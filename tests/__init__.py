"""headroom's test package: every test runs against invented homes.

Nothing in this suite may read or write a real account, sign in or setting.
Before any test module imports headroom it runs this file, which points
``HEADROOM_DIR`` and ``HOME`` at a fresh temporary folder and removes
``CLAUDE_CONFIG_DIR`` and ``CODEX_HOME``. Without that, paths.py would fall
back to the real ``~/.headroom`` and readings.py to the real ``~/.claude``.

WHAT MAKES IT RUN. unittest imports this package only when a module is named
through it, so ``discover -s tests`` and ``python3 tests/x.py`` can reach a
test without touching this file. Every test file therefore carries the two
line bootstrap in ``BOOTSTRAP`` right after its path setup, and
``tests/test_ambient_channels.py`` checks every file for it.

The scrub runs once per process: the latch lives in the environment, keyed
to the pid that set it, so a second import is a no-op and a child process
(which has another pid) scrubs again.
"""
import atexit
import os
import shutil
import tempfile

#: The bootstrap every ``tests/test_*.py`` must carry, immediately after its
#: docstring and imports. ``tests/test_ambient_channels.py`` enforces it.
BOOTSTRAP = """\
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tests  # noqa: E402,F401 hermetic bootstrap; see tests/__init__.py
"""

#: Set to the pid that ran the scrub. Never matches in a child.
_LATCH = "_HEADROOM_TESTS_SCRUBBED_PID"

if os.environ.get(_LATCH) != str(os.getpid()):
    for _variable in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"):
        os.environ.pop(_variable, None)

    _root = tempfile.mkdtemp(prefix="headroom-tests-")
    os.environ["HEADROOM_DIR"] = os.path.join(_root, "headroom")
    os.environ["HOME"] = os.path.join(_root, "home")
    os.makedirs(os.environ["HOME"])
    atexit.register(shutil.rmtree, _root, ignore_errors=True)

    os.environ[_LATCH] = str(os.getpid())
