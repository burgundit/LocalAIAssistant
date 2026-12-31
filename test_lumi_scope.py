import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import local_assistant as la
import lumi_hybrid as hybrid
import lumi_scope as scope


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "repo"
        self.root.mkdir()
        # The developer's global ignore rules (e.g. dist/) must not change fixtures.
        env = patch.dict(os.environ, {
            "LUMI_HOME": str(self.root.parent / "home"),
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.excludesFile",
            "GIT_CONFIG_VALUE_0": str(self.root.parent / "no-global-ignore"),
        })
        env.start()
        self.addCleanup(env.stop)

    def write(self, name, text):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return target

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), *args], check=True,
                              capture_output=True)

    def pack(self, **kwargs):
        return hybrid.build(self.root, "retry_save", no_model=True, **kwargs)

    @unittest.skipUnless(shutil.which("git"), "Git unavailable")
    def test_auto_profile_for_tracked_dist_and_mcp(self):
        self.git("init", "-q")
        self.write("dist/game.mjs", "export function retry_save(){return 42;}")
        self.write("game.test.mjs", "test('retry_save', () => {})")
        self.git("add", ".")
        result = self.pack()
        self.assertIn("dist/game.mjs", result.wire_content())
        explicit = self.pack(profile_name="default")
        self.assertNotIn("dist/game.mjs", explicit.wire_content())
        try:
            import local_ai_mcp_server as server
        except ImportError:
            self.skipTest("MCP optional dependency unavailable")
        self.assertIn("dist/game.mjs", server.local_ai_pack(
            "retry_save", str(self.root), no_model=True, incremental=False))

    def test_non_git_explicit_source_dist_configuration(self):
        self.write(".localassistant.json", '{"profile":"web-game"}')
        self.write("dist/game.mjs", "export function retry_save(){return 42;}")
        result = self.pack()
        self.assertIn("return 42", result.wire_content())
        classic = la.generate_pack(self.root, "retry_save", "unused",
                                   ".local-ai/pack.md", 5, 10000, 5000, 100000,
                                   True, True)
        self.assertIn("return 42", classic.content)

    def test_auto_ignores_unrelated_generated_dist(self):
        self.write("dist/bundle.mjs", "function retry_save(){return 99}")
        self.write("app.mjs", "function retry_save(){return 7}")
        result = self.pack()
        self.assertIn("return 7", result.wire_content())
        self.assertNotIn("return 99", result.wire_content())

    @unittest.skipUnless(shutil.which("git"), "Git unavailable")
    def test_gitignore_tracked_and_untracked_scope(self):
        self.git("init", "-q")
        self.write(".gitignore", "local/\n*.secret.txt\nignored.js\n")
        self.write("src/game.mjs", "function retry_save(){return 42}")
        self.write("src/new.cjs", "function retry_save(){return 43}")
        self.write("local/notes.md", "retry_save private-notes")
        self.write("key.secret.txt", "retry_save ignore-file")
        self.write("src/ignored.js", "retry_save ignore-source")
        self.git("add", "src/game.mjs")
        self.git("add", "-f", "src/ignored.js")
        result = self.pack(max_files=10)
        self.assertIn("return 42", result.wire_content())
        self.assertIn("return 43", result.wire_content())
        self.assertIn("ignore-source", result.wire_content())  # tracked Git files stay visible
        self.assertNotIn("private-notes", result.wire_content())
        self.assertNotIn("ignore-file", result.wire_content())
        sub = hybrid.build(self.root / "src", "retry_save", no_model=True)
        self.assertIn("return 42", sub.wire_content())
        self.assertNotIn("private-notes", sub.wire_content())

    def test_sensitive_path_and_content_policy(self):
        self.write("src/game.js", "function retry_save(){return 42}")
        self.write("data/portfolio.json", '{"retry_save":"fake-holdings"}')
        self.write("private/notes.md", "retry_save private-notes")
        self.write("src/ordinary.js", "retry_save = '" + "ghp_" + "x" * 40 + "'")
        self.write(".npmrc", "retry_save example-auth")
        self.write("src/credentials.prod.yaml", "retry_save fake-credentials")
        result = self.pack(max_files=12)
        self.assertEqual(result.pack.scanned_files, 1)
        self.assertIn("return 42", result.wire_content())
        for marker in ("fake-holdings", "private-notes", "ghp_" + "x" * 40,
                       "example-auth", "fake-credentials"):
            self.assertNotIn(marker, result.wire_content())

    def test_invalid_profile_is_not_silently_accepted(self):
        self.write(".localassistant.json", '{"profile": ["web-game"]}')
        self.write("game.js", "function retry_save(){return 42}")
        with self.assertRaises(ValueError):
            self.pack()

    def test_git_error_fails_closed(self):
        (self.root / ".git").mkdir()
        with patch("lumi_scope.subprocess.run", side_effect=OSError("fixture")):
            with self.assertRaises(ValueError):
                scope.git_paths(self.root)


if __name__ == "__main__":
    unittest.main()
