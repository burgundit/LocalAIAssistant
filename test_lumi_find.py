import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import lumi_find as finder


class FindTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "repo"
        self.root.mkdir()
        for name, content in {
            ".localassistant.json": '{"profile":"web-game"}',
            "dist/game.mjs": "function retry_save() {}\nretry_save();",
            "src/util.py": "def retry_save(): pass",
            "private/data.md": "retry_save never returned",
            "credentials.json": '{"retry_save":"fake"}',
            "src/secret.js": "retry_save = '" + "ghp_" + "x" * 40 + "'",
            "src/unrelated.py": "def other(): pass",
        }.items():
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")

    def test_python_safe_path_line_references(self):
        result = finder.find(self.root, "retry_save", use_rg=False)
        self.assertEqual(result["backend"], "python")
        self.assertEqual(result["profile"], "web-game")
        self.assertEqual(result["hits"], [
            {"file":"dist/game.mjs","line":1}, {"file":"dist/game.mjs","line":2},
            {"file":"src/util.py","line":1},
        ])

    @unittest.skipUnless(shutil.which("rg"), "ripgrep optional")
    def test_ripgrep_matches_python_and_reads_fewer_files(self):
        a = finder.find(self.root, "retry_save", use_rg=False)
        b = finder.find(self.root, "retry_save")
        self.assertEqual(b["backend"], "ripgrep")
        self.assertEqual(a["hits"], b["hits"])
        self.assertLess(b["files_content_checked"], a["files_content_checked"])

    def test_fallback_on_rg_error(self):
        with patch("lumi_find.shutil.which", return_value="/nonexistent/rg"), \
             patch("lumi_find.rg_matches", side_effect=RuntimeError):
            result = finder.find(self.root, "retry_save")
        self.assertEqual(result["backend"], "python")
        self.assertEqual(len(result["hits"]), 3)

    def test_input_and_result_limits(self):
        for query in ["", ".", "a b", "--evil pattern", "ghp_" + "x" * 40]:
            with self.assertRaises(ValueError):
                finder.find(self.root, query)
        result = finder.find(self.root, "retry_save", limit=1)
        self.assertEqual(len(result["hits"]), 1)
        self.assertTrue(result["limit_reached"])

    @unittest.skipUnless(shutil.which("git"), "git unavailable")
    def test_git_ignore_scope(self):
        (self.root / ".gitignore").write_text("ignored.py\n")
        (self.root / "ignored.py").write_text("retry_save")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        result = finder.find(self.root, "retry_save")
        self.assertNotIn("ignored.py", json.dumps(result))

    def test_mcp_returns_no_contents(self):
        try:
            import local_ai_mcp_server as server
        except ImportError:
            self.skipTest("MCP optional")
        result = json.loads(server.local_ai_find("retry_save", str(self.root)))
        self.assertEqual(len(result["hits"]), 3)
        self.assertNotIn("source", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
