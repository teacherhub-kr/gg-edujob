"""Regression contract for the guarded ArtMore promotion runtime budget."""

import re
from pathlib import Path
import unittest


WORKFLOW = Path(".github/workflows/promote-artmore.yml")


class ArtMorePromotionBudgetTests(unittest.TestCase):
    def test_full_candidate_detail_gate_has_observed_runtime_headroom(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        match = re.search(r"(?m)^\s*timeout-minutes:\s*(\d+)\s*$", text)
        self.assertIsNotNone(match, "promotion job must retain an explicit timeout")
        self.assertGreaterEqual(
            int(match.group(1)),
            60,
            "263-detail promotion exceeded the former 30-minute budget",
        )

    def test_canonical_files_remain_success_gated(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn('steps.promote.outcome }}" = success', text)
        self.assertIn('steps.validate.outcome }}" = success', text)
        self.assertIn("git add artmore_jobs.json", text)
        self.assertIn("Fail after preserving diagnostics", text)


if __name__ == "__main__":
    unittest.main()
