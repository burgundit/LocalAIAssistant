import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import lumi_dev as dev


@unittest.skipUnless(shutil.which("git"), "Git unavailable")
class LeaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "repo"
        self.root.mkdir()
        env = patch.dict(os.environ, {"LUMI_HOME": str(self.root.parent / "home")})
        env.start()
        self.addCleanup(env.stop)
        self.git("init", "-q")
        (self.root / "README.md").write_text("fixture")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qm", "initial")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def test_sibling_worktree_conflict_and_release(self):
        sibling = self.root.parent / "sibling"
        self.git("worktree", "add", "-qb", "fixture", str(sibling))
        one = dev.claim(self.root, "claude", "issue-1", ["src/core"])
        with self.assertRaises(dev.Conflict):
            dev.claim(sibling, "codex", "issue-2", ["SRC/CORE/game.js"])
        two = dev.claim(sibling, "codex", "issue-2", ["src/ui"])
        status = dev.status(self.root)
        self.assertEqual(len(status), 2)
        self.assertNotIn("token", status[0])
        self.assertFalse(dev.release(sibling, "wrong")["released"])
        self.assertTrue(dev.release(sibling, one["token"])["released"])
        self.assertTrue(dev.release(self.root, two["token"])["released"])
        self.assertEqual(dev.status(self.root), [])

    def test_expiration_and_full_repo_scope(self):
        with patch("lumi_dev.time.time", return_value=1000):
            first = dev.claim(self.root, "claude", "issue-1", ["."], 1)
        with patch("lumi_dev.time.time", return_value=1001):
            with self.assertRaises(dev.Conflict):
                dev.claim(self.root, "codex", "issue-2", ["docs"])
        with patch("lumi_dev.time.time", return_value=1061):
            self.assertEqual(dev.status(self.root), [])
            dev.claim(self.root, "codex", "issue-2", ["docs"])
            self.assertFalse(dev.release(self.root, first["token"])["released"])

    def test_invalid_scopes(self):
        for scope in ["../outside", "/absolute", "C:/drive", "*"]:
            with self.assertRaises(ValueError):
                dev.claim(self.root, "codex", "issue", [scope])

    def test_independent_repo_leases(self):
        other = self.root.parent / "other"
        other.mkdir()
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        dev.claim(self.root, "codex", "one", ["."])
        dev.claim(other, "claude", "two", ["."])
        self.assertEqual(len(dev.status(other)), 1)


class CommonInstructionsTests(unittest.TestCase):
    def test_agent_guides_identical(self):
        here = Path(__file__).resolve().parent
        self.assertEqual((here / "AGENTS.md").read_bytes(), (here / "CLAUDE.md").read_bytes())


if __name__ == "__main__":
    unittest.main()
