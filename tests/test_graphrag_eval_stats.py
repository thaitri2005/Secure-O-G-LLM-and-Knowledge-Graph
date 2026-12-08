"""Tests for Track B statistical evaluation, error taxonomy, ablation, and scale projection."""
from __future__ import annotations

import unittest
from pathlib import Path

from graphrag import bench, eval_stats

ROOT = Path(__file__).resolve().parents[1]


class EvalStatsTests(unittest.TestCase):
    def test_wilson_interval_bounds(self):
        lo, hi = eval_stats.wilson_interval(28, 31)
        self.assertGreater(lo, 0.70)
        self.assertLess(hi, 1.0)
        self.assertLess(lo, 28 / 31)
        self.assertGreater(hi, 28 / 31)
        self.assertEqual(eval_stats.wilson_interval(0, 0), (0.0, 0.0))

    def test_bootstrap_ci_deterministic(self):
        vals = [1.0, 1.0, 0.0, 1.0, 0.0, 1.0, 1.0, 1.0]
        c1 = eval_stats.bootstrap_ci(vals, n_boot=500, seed=7)
        c2 = eval_stats.bootstrap_ci(vals, n_boot=500, seed=7)
        self.assertEqual(c1, c2)
        self.assertLessEqual(c1[0], sum(vals) / len(vals))
        self.assertGreaterEqual(c1[1], sum(vals) / len(vals))

    def test_mcnemar_exact_and_large_sample(self):
        a = [True] * 10 + [False] * 10
        b = [True] * 10 + [True] * 9 + [False]
        res = eval_stats.mcnemar_test(a, b)
        self.assertEqual((res["b_wins"], res["a_wins"], res["n"]), (9, 0, 20))
        self.assertLess(res["p_value"], 0.01)
        self.assertGreater(res["diff"], 0.0)
        # Large discordant count (>25) uses continuity-corrected chi2 branch
        a2 = [False] * 30 + [True] * 2
        b2 = [True] * 30 + [False] * 2
        res2 = eval_stats.mcnemar_test(a2, b2)
        self.assertLess(res2["p_value"], 0.001)

    def test_error_taxonomy(self):
        self.assertEqual(eval_stats.classify_error({"correct": True}), "right")
        self.assertEqual(eval_stats.classify_error({"correct": False, "retrieved_gold": False}), "retrieval_miss")
        self.assertEqual(eval_stats.classify_error({"correct": False, "rightly_routed": False}), "routing_miss")
        self.assertEqual(eval_stats.classify_error({"correct": False, "status": "not_stated"}), "abstention")
        self.assertEqual(
            eval_stats.classify_error({"correct": False, "reasoning_score": {"unsupported_claims": 2}}),
            "unsupported_claim",
        )
        self.assertEqual(eval_stats.classify_error({"correct": False, "status": "answered"}), "wrong_value")

    def test_progressive_ablation_and_bench_report(self):
        ab = eval_stats.progressive_ablation(ROOT / "graphrag" / "results")
        self.assertEqual(len(ab), 7)
        self.assertTrue(all(x["present"] for x in ab))
        out = bench.report(ROOT / "graphrag" / "results")
        self.assertIn("Track B Progressive Ablation (B0 -> B5)", out)
        self.assertIn("Error Taxonomy", out)
        self.assertIn("Scale Reliability Projection", out)

    def test_compare_with_stats_on_recorded_runs(self):
        out = bench.compare(["E14_answers_bm25_k5_qwen3-4b", "E17_answers_bm25_k5_qwen3-8b"], stats=True)
        self.assertIn("Statistical intervals & paired comparisons", out)
        self.assertIn("McNemar p", out)


if __name__ == "__main__":
    unittest.main()
