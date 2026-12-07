"""install.sh does only what the README says, in an invented HOME."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tests  # noqa: E402,F401 hermetic bootstrap; see tests/__init__.py

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def everything_under(root):
    found = set()
    for directory, dirs, files in os.walk(root):
        for name in dirs + files:
            found.add(os.path.relpath(os.path.join(directory, name), root))
    return found


@unittest.skipUnless(shutil.which("bash") and os.name != "nt",
                     "install.sh is a bash script")
class Installer(unittest.TestCase):
    def run_install(self, home, *args):
        env = {key: value for key, value in os.environ.items()
               if key != "HEADROOM_BIN_DIR"}
        # Apple's own Python writes its cache under HOME unless told not to
        env.update({"HOME": home, "PYTHONDONTWRITEBYTECODE": "1",
                    "PATH": os.defpath + os.pathsep
                    + os.path.dirname(sys.executable)})
        return subprocess.run(["bash", os.path.join(REPO, "install.sh"),
                               *args], env=env, capture_output=True,
                              text=True, timeout=60)

    def test_it_makes_one_link_and_nothing_else(self):
        with tempfile.TemporaryDirectory() as home:
            result = self.run_install(home)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(everything_under(home),
                             {".local", ".local/bin", ".local/bin/headroom"})
            link = os.path.join(home, ".local", "bin", "headroom")
            self.assertTrue(os.path.islink(link))
            self.assertEqual(os.readlink(link),
                             os.path.join(REPO, "bin", "headroom"))
            self.assertIn("headroom connect", result.stdout)

    def test_it_refuses_to_replace_another_file(self):
        with tempfile.TemporaryDirectory() as home:
            target = os.path.join(home, ".local", "bin", "headroom")
            os.makedirs(os.path.dirname(target))
            with open(target, "w") as handle:
                handle.write("someone else's file\n")
            result = self.run_install(home)
            self.assertEqual(result.returncode, 1)
            self.assertIn("refusing to overwrite", result.stderr)
            with open(target) as handle:
                self.assertEqual(handle.read(), "someone else's file\n")


if __name__ == "__main__":
    unittest.main()
