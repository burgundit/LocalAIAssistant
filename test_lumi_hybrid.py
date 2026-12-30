import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import local_assistant as la
import lumi_hybrid as h


class HybridIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "route.py").write_text(
            "# filler\n" * 800 + "def retry_save(): return 42\n", encoding="utf-8")

    def test_installed_model_required(self):
        with patch.object(la, "ollama_tags", return_value={"models": [{"name": "other"}]}):
            self.assertFalse(h.local_ready("target"))
        with patch.object(la, "ollama_tags", return_value={"models": [{"name": "target"}]}):
            self.assertTrue(h.local_ready("target"))

    def test_unavailable_model(self):
        with patch.object(la, "ollama_tags", side_effect=ConnectionError):
            self.assertFalse(h.local_ready("target"))

    def test_offline_pack_preserves_deep_evidence(self):
        with patch.object(h, "local_ready", return_value=False), \
                patch.object(la, "ollama_request", side_effect=AssertionError("unexpected call")):
            result = h.build(self.root, "retry_save")
        self.assertEqual(result.mode, "extract_offline")
        self.assertIn("def retry_save(): return 42", result.pack.content)
        self.assertEqual(result.metrics()["delivered_estimated_tokens"],
                         la.estimate_tokens(result.wire_content()))
        self.assertIn("retry_save(): return 42", result.wire_content())
        self.assertNotIn(str(self.root), result.wire_content())
        self.assertLess(result.metrics()["delivered_estimated_tokens"],
                        result.metrics()["legacy_pack_estimated_tokens"])
        self.assertFalse(result.metrics()["cloud_executed"])

    def test_explicit_extract_skips_probe(self):
        with patch.object(h, "local_ready", side_effect=AssertionError("unexpected probe")):
            self.assertEqual(h.build(self.root, "retry_save", no_model=True).mode,
                             "extract_requested")

    def test_model_failure_fallback(self):
        with patch.object(h, "local_ready", return_value=True), \
                patch.object(la, "model_pack", side_effect=ConnectionError):
            result = h.build(self.root, "retry_save")
        self.assertEqual(result.mode, "extract_after_local_error")
        self.assertIn("retry_save(): return 42", result.pack.content)

    def test_cached_model_summary_reused_and_invalidated(self):
        with patch.object(h, "local_ready", return_value=True), \
                patch.object(la, "model_pack", return_value="retry_save returns 42") as call:
            first = h.build(self.root, "retry_save")
            second = h.build(self.root, "retry_save")
            self.assertFalse(first.pack.cache_hit)
            self.assertTrue(second.pack.cache_hit)
            self.assertEqual(call.call_count, 1)
            (self.root / "route.py").write_text("def retry_save(): return 43")
            third = h.build(self.root, "retry_save")
            self.assertFalse(third.pack.cache_hit)
            self.assertEqual(call.call_count, 2)

    def test_policy_never_submits_or_spends(self):
        with patch.object(h, "local_ready", return_value=False):
            args = dict(urgent=True, estimated_tokens=100, remaining_tokens=100)
            self.assertEqual(h.plan("model", **args)["route"], "queue")
            approved = h.plan("model", cloud_authorized=True, **args)
            self.assertEqual(approved["route"], "cloud")
            self.assertFalse(approved["cloud_executed"])
            self.assertFalse(approved["queued"])

    def test_invalid_limits(self):
        with self.assertRaises(ValueError):
            h.build(self.root, "retry_save", max_files=0)

    def test_env_variants_are_ignored(self):
        (self.root / ".env.testing.json").write_text("retry_save = 'synthetic secret'")
        result = h.build(self.root, "retry_save", no_model=True)
        self.assertNotIn("synthetic secret", result.pack.content)

    def test_no_follow_symlinks(self):
        with tempfile.TemporaryDirectory() as outside:
            target = Path(outside) / "private.py"
            target.write_text("retry_save = 'synthetic secret'")
            try:
                (self.root / "leak.py").symlink_to(target)
                (self.root / "linked").symlink_to(outside, target_is_directory=True)
            except OSError:
                self.skipTest("symlinks unavailable")
            result = h.build(self.root, "retry_save", no_model=True)
            self.assertNotIn("synthetic secret", result.pack.content)

    def test_custom_pack_in_reserved_directory(self):
        target = self.root / ".local-ai" / "custom.md"
        (self.root / ".localassistant.json").write_text(
            json.dumps({"output": ".local-ai/custom.md"}), encoding="utf-8")
        result = h.build(self.root, "retry_save", no_model=True, no_cache=True)
        self.assertEqual(result.pack.output_path, target.resolve())
        self.assertTrue(target.is_file())
        # Overwriting a prior generated pack at its authorized destination is normal.
        h.build(self.root, "retry_save", no_model=True, no_cache=True, output=target)
        self.assertIn("retry_save", target.read_text(encoding="utf-8"))

    def test_repo_output_config_cannot_overwrite_other_files(self):
        original = self.root / "README.md"
        original.write_text("original", encoding="utf-8")
        with tempfile.TemporaryDirectory() as outside:
            target = Path(outside) / "outside.md"
            target.write_text("original-outside", encoding="utf-8")
            for value in (str(target), "../outside.md", "README.md",
                          ".local-ai/../README.md", ".local-ai/not-a-pack.py",
                          ".local-ai/child/pack.md"):
                with self.subTest(output=value):
                    (self.root / ".localassistant.json").write_text(
                        json.dumps({"output": value}), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        h.build(self.root, "retry_save", no_model=True, no_cache=True)
                    self.assertEqual(target.read_text(encoding="utf-8"), "original-outside")
                    self.assertEqual(original.read_text(encoding="utf-8"), "original")

    def test_output_link_parent_and_file_are_rejected(self):
        with tempfile.TemporaryDirectory() as outside:
            other = Path(outside)
            target = other / "pack.md"
            target.write_text("original", encoding="utf-8")
            directory = self.root / ".local-ai"
            try:
                directory.symlink_to(other, target_is_directory=True)
            except OSError:
                self.skipTest("symlinks unavailable")
            with self.assertRaises(ValueError):
                h.build(self.root, "retry_save", no_model=True, no_cache=True,
                        output=directory / "pack.md")
            directory.unlink()
            directory.mkdir()
            try:
                (directory / "pack.md").symlink_to(target)
            except OSError:
                self.skipTest("symlinks unavailable")
            with self.assertRaises(ValueError):
                h.build(self.root, "retry_save", no_model=True, no_cache=True,
                        output=directory / "pack.md")
            self.assertEqual(target.read_text(encoding="utf-8"), "original")

    def test_worker_preserves_private_output_and_ignores_repo_config(self):
        (self.root / ".localassistant.json").write_text(
            json.dumps({"output": "README.md"}), encoding="utf-8")
        with tempfile.TemporaryDirectory() as outside:
            target = Path(outside) / "packs" / "context-pack.md"
            result = h.build(self.root, "retry_save", no_model=True, no_cache=True,
                             worker=True, output=target)
            self.assertEqual(result.pack.output_path, target.resolve())
            self.assertTrue(target.is_file())
            self.assertFalse((self.root / "README.md").exists())

    def test_classic_pack_rejects_unsafe_output(self):
        target = self.root / "README.md"
        target.write_text("original", encoding="utf-8")
        with self.assertRaises(ValueError):
            la.generate_pack(self.root, "retry_save", "unused", str(target),
                             5, 10000, 5000, 100000, True, True)
        self.assertEqual(target.read_text(encoding="utf-8"), "original")

    def test_mcp_integration(self):
        try:
            import local_ai_mcp_server as server
        except ImportError:
            self.skipTest("MCP optional dependency unavailable")
        with patch.object(h, "local_ready", return_value=False):
            output = server.local_ai_pack("retry_save", str(self.root))
            self.assertIn("extract_offline", output)
            self.assertIn("def retry_save(): return 42", output)
            self.assertIn('"route": "queue"', server.local_ai_route())


if __name__ == "__main__":
    unittest.main()
