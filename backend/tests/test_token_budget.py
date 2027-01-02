import unittest

from tests._env import bootstrap_test_env

bootstrap_test_env()

from app.core.token_budget import (  # noqa: E402
    PROVIDER_BUDGETS,
    cap_output_tokens,
    estimate_messages_tokens,
    estimate_tokens,
    get_budget,
    strip_stale_citation_tags,
    trim_history,
    truncate_to_tokens,
)


class TokenBudgetTests(unittest.TestCase):
    def test_get_budget_routing(self):
        self.assertEqual(get_budget("groq").provider, "groq")
        self.assertEqual(get_budget("gemini").provider, "gemini")
        self.assertEqual(get_budget("gemini-3.8-flash").provider, "gemini")
        self.assertEqual(get_budget("google").provider, "gemini")
        self.assertEqual(get_budget("").provider, "groq")

    def test_estimate_tokens_ascii_and_non_ascii(self):
        self.assertEqual(estimate_tokens(""), 0)
        self.assertEqual(estimate_tokens("abcd"), 1)
        self.assertEqual(estimate_tokens("abcdefgh"), 2)
        hindi = "यह एक परीक्षण है"
        self.assertGreater(estimate_tokens(hindi), estimate_tokens("a" * len(hindi)))

    def test_cap_output_tokens_floors_and_ceilings(self):
        self.assertEqual(cap_output_tokens(None, "groq"), PROVIDER_BUDGETS["groq"].default_output_tokens)
        self.assertEqual(cap_output_tokens(0, "gemini"), PROVIDER_BUDGETS["gemini"].default_output_tokens)
        self.assertEqual(cap_output_tokens(100, "groq", model_id="openai/gpt-oss-120b"), 512)
        self.assertEqual(cap_output_tokens(100, "groq", model_id="qwen/qwen3.8-27b"), 256)
        self.assertEqual(cap_output_tokens(9999, "groq"), PROVIDER_BUDGETS["groq"].max_output_tokens)
        self.assertEqual(cap_output_tokens(9999, "gemini"), PROVIDER_BUDGETS["gemini"].max_output_tokens)

    def test_strip_stale_citation_tags(self):
        self.assertEqual(
            strip_stale_citation_tags("Fact one [S1], two [S2, S3], three \u3010S4\u3011, four \uff3bS5\uff3d. Keep arr[S1]!"),
            "Fact one, two, three, four. Keep arr[S1]!",
        )
        self.assertEqual(strip_stale_citation_tags(""), "")

    def test_truncate_to_tokens_respects_limit(self):
        long_text = " ".join(["word"] * 200)
        clipped = truncate_to_tokens(long_text, 25)
        self.assertTrue(clipped.endswith("..."))
        self.assertLessEqual(estimate_tokens(clipped), 25)
        self.assertEqual(truncate_to_tokens("short text", 25), "short text")
        self.assertEqual(truncate_to_tokens(long_text, 0), "")

    def test_trim_history_keeps_last_assistant_fuller_and_strips_citations(self):
        budget = get_budget("groq")
        history = [
            {"role": "user", "content": "old u1 " * 120},
            {"role": "assistant", "content": "old a1 " * 120},
            {"role": "user", "content": "old u2 " * 120},
            {"role": "assistant", "content": "Latest answer [S1] " + ("detail " * 250)},
            {"role": "user", "content": "follow up question"},
        ]
        trimmed = trim_history(history, budget)
        self.assertLessEqual(estimate_messages_tokens(trimmed), budget.history_max)
        self.assertEqual(trimmed[-1]["role"], "user")
        assistant_msgs = [m for m in trimmed if m["role"] == "assistant"]
        self.assertGreaterEqual(len(assistant_msgs), 1)
        last_assistant = assistant_msgs[-1]["content"]
        self.assertNotIn("[S1]", last_assistant)
        self.assertGreater(estimate_tokens(last_assistant), budget.older_turn_cap)


if __name__ == "__main__":
    unittest.main()
