import tempfile
import unittest
from pathlib import Path

from setup_global import BEGIN, END, RULES, update_file, update_text


class SetupGlobalTests(unittest.TestCase):
    def test_keeps_user_text_and_is_idempotent(self):
        once = update_text("# 내 규칙\n\n- 한국어로 답하기\n")
        self.assertTrue(once.startswith("# 내 규칙\n\n- 한국어로 답하기\n"))
        self.assertIn(RULES, once)
        self.assertEqual(update_text(once), once)

    def test_replaces_old_block_and_keeps_text_after_it(self):
        updated = update_text(f"앞\n\n{BEGIN}\n옛 규칙\n{END}\n\n뒤\n")
        self.assertNotIn("옛 규칙", updated)
        self.assertEqual(updated.count(BEGIN), 1)
        self.assertEqual(update_text(updated, remove=True), "앞\n\n뒤\n")

    def test_unpaired_marker_is_refused(self):
        with self.assertRaises(ValueError):
            update_text(f"앞\n{BEGIN}\n뒤\n")

    def test_file_keeps_crlf_and_restores_on_remove(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nested" / "AGENTS.md"
            self.assertTrue(update_file(path))
            original = "# 규칙\r\n- 유지\r\n".encode("utf-8")
            path.write_bytes(original)
            self.assertTrue(update_file(path))
            self.assertNotIn(b"\n", path.read_bytes().replace(b"\r\n", b""))
            self.assertFalse(update_file(path))
            self.assertTrue(update_file(path, remove=True))
            self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
