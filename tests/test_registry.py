"""Exercise tag selection and offline restore against an isolated local Git repository."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from naxos import packages, registry


class RegistryTests(unittest.TestCase):
    def test_constraints(self):
        tags = ["v0.1.3", "0.2.0", "1.2.3", "1.3.1", "v2.0.0", "3.0.0-rc1"]
        self.assertEqual(registry.select(tags, "^0.1.0"), "v0.1.3")
        self.assertEqual(registry.select(tags, "~1.2.0"), "1.2.3")
        self.assertEqual(registry.select(tags, "^1.0.0"), "1.3.1")
        self.assertEqual(registry.select(tags, "*"), "v2.0.0")
        with self.assertRaises(ValueError):
            registry.source("ssh://host/project")

    def test_restore(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            repo = root/"library"
            repo.mkdir()
            def git(*args):
                subprocess.run(["git", "-c", "user.name=CI", "-c", "user.email=ci@example.org",
                                *args], cwd=repo, capture_output=True, check=True)
            git("init")
            file = repo/"lib.nax"
            file.write_text("fn one(){}")
            git("add", "lib.nax")
            git("commit", "-m", "one")
            git("tag", "v1.0.0")
            previous = Path.cwd()
            try:
                os.chdir(root)
                packages.manage("init")
                packages.manage("add", "dep", repo.as_uri(), "^1.0.0")
                old = packages.resolve(root, "@dep/lib.nax")
                old.parent.rename(root/"original")
                file.write_text("fn two(){}")
                git("commit", "-am", "two")
                git("tag", "v1.1.0")
                packages.manage("fetch")
                self.assertEqual(old.read_text(), "fn one(){}")
                packages.manage("update")
                self.assertEqual(packages.resolve(root,"@dep/lib.nax").read_text(), "fn two(){}")
            finally:
                os.chdir(previous)
