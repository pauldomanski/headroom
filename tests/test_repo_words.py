"""Words that must not appear in the repository as it stands.

Sign in files, tokens and the usage endpoint are named only in a sentence of
the README, SECURITY.md or docs/ that says headroom never reads them. The words
are assembled from parts so this file does not contain them. Your own private
names can be checked too: put one on each line of a file outside the
repository and name that file in HEADROOM_PRIVATE_WORDS.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tests  # noqa: E402,F401 hermetic bootstrap; see tests/__init__.py

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP_DIRS = {".git", "__pycache__", "target", "node_modules"}
TEXT_SUFFIXES = {".py", ".md", ".html", ".js", ".jsx", ".css", ".json", ".sh",
                 ".ps1", ".rs", ".toml", ".plist", ".yml", ".yaml", ".txt",
                 ""}
DOC_EXCEPTIONS = ("README.md", "SECURITY.md", "docs" + os.sep)

SECRET_WORDS = [
    "oauth" + "/usage", "refresh" + "_token", "refresh" + "Token",
    "access" + "_token", "access" + "Token", ".credentials" + ".json",
    "auth" + ".json", "api.anthropic" + ".com", "Key" + "chain",
]


def text_files():
    for directory, dirs, files in os.walk(ROOT):
        dirs[:] = [name for name in dirs if name not in SKIP_DIRS]
        for name in files:
            path = os.path.join(directory, name)
            if os.path.splitext(name)[1] not in TEXT_SUFFIXES:
                continue
            if name == "Cargo.lock":
                continue
            try:
                with open(path, encoding="utf-8") as handle:
                    yield os.path.relpath(path, ROOT), handle.read()
            except (UnicodeDecodeError, OSError):
                continue


class RepositoryWords(unittest.TestCase):
    def test_secret_words_only_in_a_never_sentence(self):
        found = []
        for relative, text in text_files():
            for number, line in enumerate(text.splitlines(), 1):
                for word in SECRET_WORDS:
                    if word.lower() not in line.lower():
                        continue
                    allowed = (relative.startswith(DOC_EXCEPTIONS)
                               and "never" in line.lower())
                    if not allowed:
                        found.append(f"{relative}:{number}: {word}")
        self.assertEqual(found, [])

    @unittest.skipUnless(os.environ.get("HEADROOM_PRIVATE_WORDS"),
                         "HEADROOM_PRIVATE_WORDS names no file")
    def test_no_private_names_anywhere(self):
        with open(os.environ["HEADROOM_PRIVATE_WORDS"],
                  encoding="utf-8") as handle:
            words = [line.strip() for line in handle if line.strip()]
        self.assertTrue(words)
        found = [f"{relative}: word {number}"
                 for relative, text in text_files()
                 for number, word in enumerate(words, 1)
                 if word.lower() in text.lower()]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
