import tempfile
import unittest
from pathlib import Path
from unittest import mock

import local_assistant
from local_assistant import (
    MAX_CONTEXT,
    Candidate,
    context_size,
    fit_candidates,
    model_pack,
    cache_key,
    deterministic_pack,
    estimate_tokens,
    excerpt,
    generate_pack,
    is_text_file,
    load_config,
    query_terms,
    select_candidates,
)


class LocalAssistantTests(unittest.TestCase):
    def test_query_terms_removes_common_korean_words(self):
        self.assertEqual(query_terms("로그인 관련 파일을 찾아 요약해줘"), ["로그인"])

    def test_selection_prioritizes_path_and_content_matches(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "auth").mkdir()
            (root / "auth" / "LoginService.cs").write_text("class LoginService {}", encoding="utf-8")
            (root / "Unrelated.cs").write_text("class Unrelated {}", encoding="utf-8")
            selected, scanned_files, _ = select_candidates(root, "login service", 10, 10_000, 5_000, 10_000)
            self.assertEqual(scanned_files, 2)
            self.assertEqual(selected[0].relative, "auth/LoginService.cs")

    def test_large_file_does_not_consume_entire_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "one.md").write_text("flow " * 10_000, encoding="utf-8")
            (root / "two.py").write_text("flow = True", encoding="utf-8")
            selected, _, _ = select_candidates(root, "flow", 10, 10_000, 5_000, 100_000)
            self.assertEqual(len(selected), 2)
            self.assertLessEqual(len(selected[0].text), 5_000)

    def test_selection_diversifies_code_tests_and_docs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "guide.md").write_text("wave " * 100, encoding="utf-8")
            (root / "Wave.cs").write_text("class Wave {}", encoding="utf-8")
            (root / "WaveTests.cs").write_text("class WaveTests {}", encoding="utf-8")
            selected, _, _ = select_candidates(root, "wave", 3, 10_000, 5_000, 100_000)
            self.assertEqual({item.relative for item in selected}, {"guide.md", "Wave.cs", "WaveTests.cs"})

    def test_token_estimate_is_positive(self):
        self.assertGreater(estimate_tokens("한글 and English"), 0)

    def test_sensitive_files_are_excluded(self):
        self.assertFalse(is_text_file(Path(".env")))
        self.assertFalse(is_text_file(Path("settings.local.json")))
        self.assertFalse(is_text_file(Path("private.key")))

    def test_config_loads_json_object(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".localassistant.json").write_text('{"max_files": 4}', encoding="utf-8")
            self.assertEqual(load_config(root)["max_files"], 4)

    def test_generate_pack_without_model_returns_deterministic_content(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Wave.cs").write_text("class Wave {}", encoding="utf-8")
            pack = generate_pack(
                root, "wave", "unused-model", ".local-ai/context-pack.md",
                max_files=5, max_chars=10_000, max_chars_per_file=5_000,
                max_file_bytes=100_000, no_model=True, no_cache=True,
            )
            self.assertIn("Wave.cs", pack.content)
            self.assertIn("Evidence index", pack.content)
            self.assertTrue(pack.output_path.is_file())
            self.assertFalse(pack.used_model)

    def test_generate_pack_raises_when_no_files_match(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(LookupError):
                generate_pack(
                    root, "nothing here", "unused-model", ".local-ai/context-pack.md",
                    max_files=5, max_chars=10_000, max_chars_per_file=5_000,
                    max_file_bytes=100_000, no_model=True, no_cache=True,
                )

    def test_cache_key_changes_when_source_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "a.py"
            first = type("Item", (), {"relative": "a.py", "text": "one"})()
            second = type("Item", (), {"relative": "a.py", "text": "two"})()
            self.assertNotEqual(cache_key("q", "m", [first]), cache_key("q", "m", [second]))

    def test_context_size_covers_prompt_and_stays_within_model_limit(self):
        self.assertEqual(context_size("짧은 질문", 500), 4096)
        prompt = "a" * 60_000
        self.assertGreaterEqual(context_size(prompt, 700), estimate_tokens(prompt) + 700)
        self.assertEqual(context_size("가" * 200_000, 700), MAX_CONTEXT)

    def test_model_pack_sends_everything_within_requested_context(self):
        selected = [Candidate(Path(f"{i}.md"), f"{i}.md", "가" * 16_000, 1) for i in range(5)]
        with mock.patch.object(local_assistant, "ollama_request", return_value={"response": "요약"}) as request:
            model_pack("질문 원문", selected, "m")
        payload = request.call_args.args[1]
        options = payload["options"]
        self.assertIn("질문 원문", payload["prompt"])
        self.assertTrue(all(f"FILE: {i}.md" in payload["prompt"] for i in range(5)))
        self.assertLessEqual(estimate_tokens(payload["prompt"]) + options["num_predict"], options["num_ctx"])

    def test_fit_candidates_leaves_small_input_unchanged(self):
        selected = [Candidate(Path("a.md"), "a.md", "text", 1)]
        self.assertIs(fit_candidates(selected, 1000, []), selected)

    def test_query_terms_strips_korean_particles(self):
        self.assertEqual(query_terms("보스가 도발에 저항하는지"), ["보스", "도발", "저항"])

    def test_excerpt_finds_answer_deep_in_file(self):
        lines = [f"threat line {i}" for i in range(1000)]
        lines[724] = "float resistance = config.tauntResistance;"
        result = excerpt("\n".join(lines), ["threat", "resistance"], 2_000)
        self.assertIn("config.tauntResistance", result)
        self.assertRegex(result, r"\[lines \d+-741\]")
        self.assertLessEqual(len(result), 2_000)

    def test_excerpt_without_match_uses_start_and_short_file_is_whole(self):
        self.assertEqual(excerpt("abcdef" * 100, ["zzz"], 50), ("abcdef" * 100)[:50])
        self.assertEqual(excerpt("short", ["zzz"], 50), "short")

    def test_no_model_pack_shows_matching_part(self):
        text = "\n".join(["filler text here"] * 900 + ["def retry_save(): pass"])
        item = Candidate(Path("a.py"), "a.py", text[:100], 1, text)
        self.assertIn("def retry_save()", deterministic_pack("retry_save", [item]))


if __name__ == "__main__":
    unittest.main()
