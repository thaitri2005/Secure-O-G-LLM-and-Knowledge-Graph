"""Tests for Track B LLM-as-a-Judge harness and Rogan-Gladen calibration."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from graphrag import judge
from tests.test_graphrag_bench import StubServer


class JudgeTests(unittest.TestCase):
    def test_cohens_kappa_and_rogan_gladen(self):
        self.assertAlmostEqual(judge.cohens_kappa(8, 1, 9, 2), 0.70, places=2)
        self.assertEqual(judge.cohens_kappa(0, 0, 0, 0), 0.0)
        adj = judge.rogan_gladen(0.80, 0.90, 0.90)
        self.assertIsNotNone(adj)
        self.assertAlmostEqual(adj, 0.875, places=3)
        # Zero discrimination (sens + spec <= 1.0) returns None
        self.assertIsNone(judge.rogan_gladen(0.5, 0.5, 0.5))

    def test_calibrate_summary(self):
        verdicts = [
            {"id": "q1", "verdict": "pass"},
            {"id": "q2", "verdict": "fail"},
            {"id": "q3", "verdict": "pass"},
            {"id": "q4", "verdict": "fail"},
        ]
        human = [
            {"id": "q1", "verdict": "pass"},
            {"id": "q2", "verdict": "fail"},
            {"id": "q3", "verdict": "fail"},
            {"id": "q4", "verdict": "fail"},
        ]
        cal = judge.calibrate(verdicts, human)
        self.assertEqual(cal["n_calibrated"], 4)
        self.assertEqual(cal["confusion"], {"tp": 1, "fp": 1, "tn": 2, "fn": 0})
        self.assertEqual(cal["sensitivity"], 1.0)
        self.assertEqual(cal["specificity"], round(2 / 3, 4))

    def test_judge_run_against_stub_server_and_resume(self):
        server = StubServer()
        self.addCleanup(server.close)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = root / "stub.json"
            profile.write_text(json.dumps({"base_url": server.url, "hosted": False, "model": "qwen3-8b"}), encoding="utf-8")
            run_file = root / "run.json"
            run_file.write_text(json.dumps({"rows": [{"id": "q1", "question": "Depth?", "answer_text": "1955 ft", "expected": "1955 ft"}]}), encoding="utf-8")
            out_file = root / "verdicts.json"
            res = judge.judge_run(run_file, str(profile), out_file)
            self.assertEqual(len(res["verdicts"]), 1)
            self.assertEqual(server.chat_calls, 1)
            # Resume skips already-judged row
            res2 = judge.judge_run(run_file, str(profile), out_file, resume=True)
            self.assertEqual(len(res2["verdicts"]), 1)
            self.assertEqual(server.chat_calls, 1)


if __name__ == "__main__":
    unittest.main()
