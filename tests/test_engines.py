"""The choice of provider, model and effort: parsing, the old strings of the extensions, the capability passports."""
import tests  # noqa: F401 — keeps the machine's settings out
import unittest

from core import engines
from core.engines import Choice


class Choices(unittest.TestCase):
    def test_new_strings_roundtrip(self):
        for choice in (Choice("claude", "opus", ""), Choice("codex", "gpt-6.2-sol", ""),
                       Choice("agy", "gemini-4-neon", ""), Choice("opencode", "deepseek/deepseek-v4-pro", ""),
                       Choice("opencode", "openrouter/~moonshotai/kimi-latest", "")):
            self.assertEqual(engines.parse(engines.dump(choice)), choice, choice)

    def test_legacy_table(self):
        for old, want in (
                ("codex/gpt-6.2-sol", Choice("codex", "gpt-6.2-sol", "")),
                ("claude-agy-gemini-4-hydrogen-high", Choice("agy", "gemini-4-hydrogen", "high")),
                ("claude-agy-claude-sonnet-5-5-high", Choice("agy", "claude-sonnet-5-5", "high")),
                ("claude-agy-gemini-pro-orchestrator", Choice("agy", "gemini-pro-orchestrator", "")),
                ("claude-agy-hydrogen", Choice("agy", "gemini-4-hydrogen", "high")),
                ("claude-agy", Choice("agy", "", "")),
                ("claude-deepseek", Choice("opencode", "deepseek/deepseek-v4-pro", "")),
                ("claude-kimi", Choice("opencode", "openrouter/~moonshotai/kimi-latest", "")),
                ("claude-qwen", Choice("opencode", "lmstudio/qwen/qwen3-coder-30b", "")),
                ("opus", Choice("claude", "opus", "")),
                ("sonnet", Choice("claude", "sonnet", "")),
                ("claude-sonnet-5-5", Choice("claude", "claude-sonnet-5-5", ""))):
            self.assertEqual(engines.parse(old), want, old)

    def test_agy_effort_suffix_is_split(self):
        self.assertEqual(engines.parse("claude-agy-gemini-4-neon-high"), Choice("agy", "gemini-4-neon", "high"))
        self.assertEqual(engines.parse("claude-agy-gemini-4-neon-xhigh"), Choice("agy", "gemini-4-neon", "high"))
        self.assertEqual(engines.parse("agy/gemini-4-neon-low"), Choice("agy", "gemini-4-neon", "low"))
        self.assertEqual(engines.agy_id("gemini-4-neon", "low"), "gemini-4-neon-low")
        self.assertEqual(engines.agy_id("gemini-pro-orchestrator", ""), "gemini-pro-orchestrator")

    def test_unknown_string_is_claude(self):
        self.assertEqual(engines.parse("some-model").provider, "claude")

    def test_empty_means_inherit(self):
        for text in ("", None, "default", "  "):
            self.assertEqual(engines.parse(text), engines.EMPTY)
            self.assertEqual(engines.provider_of(text), "")

    def test_provider_of(self):
        self.assertEqual(engines.provider_of("codex/x"), "codex")
        self.assertEqual(engines.provider_of("claude-deepseek"), "opencode")
        self.assertEqual(engines.provider_of("opencode/lmstudio/qwen/qwen3-coder-30b"), "opencode")

    def test_normalize_uses_the_effort_of_an_old_string_and_drops_a_foreign_one(self):
        self.assertEqual(engines.normalize("claude-agy-gemini-4-neon-medium"), ("agy/gemini-4-neon", "medium"))
        self.assertEqual(engines.normalize("agy/gemini-4-neon", "low"), ("agy/gemini-4-neon", "low"))
        self.assertEqual(engines.normalize("agy/gemini-4-neon", "max"), ("agy/gemini-4-neon", ""))   # agy has no max
        self.assertEqual(engines.normalize("opencode/deepseek/deepseek-v4-pro", "high"),
                         ("opencode/deepseek/deepseek-v4-pro", ""))
        self.assertEqual(engines.normalize("opus", "max"), ("opus", "max"))


class Passports(unittest.TestCase):
    def test_caps_cover_all_providers(self):
        for provider in engines.PROVIDERS:
            self.assertEqual(set(engines.caps(provider)._fields), set(engines.Capabilities._fields))
        with self.assertRaises(KeyError) as ctx:
            engines.caps("gemini")
        self.assertIn("claude", str(ctx.exception))

    def test_efforts_per_provider(self):
        self.assertEqual(engines.caps("claude").efforts, ("low", "medium", "high", "xhigh", "max"))
        self.assertEqual(engines.caps("codex").efforts[-1], "ultra")
        self.assertEqual(engines.caps("agy").efforts, ("low", "medium", "high"))
        self.assertEqual(engines.caps("opencode").efforts, ())

    def test_only_opencode_shares_a_server(self):
        self.assertEqual([p for p in engines.PROVIDERS if engines.caps(p).shared_server], ["opencode"])


if __name__ == "__main__":
    unittest.main()
