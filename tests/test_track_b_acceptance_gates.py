"""Verify 1:1 parity between Track B ACCEPTANCE_CRITERIA.md and track_b_gates_v1.json."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from graphrag import bench

ROOT = Path(__file__).resolve().parents[1]


class TrackBAcceptanceGatesTests(unittest.TestCase):
    def test_doc_and_json_gate_ids_match(self):
        doc_text = (ROOT / "docs" / "tracks" / "B-graphrag" / "ACCEPTANCE_CRITERIA.md").read_text(encoding="utf-8")
        doc_ids = set(re.findall(r"`(b\d+-[a-z0-9-]+)`", doc_text))
        gates_json = json.loads((ROOT / "configs" / "benchmarks" / "track_b_gates_v1.json").read_text(encoding="utf-8"))
        json_ids = {g["id"] for g in gates_json["gates"]}
        self.assertEqual(doc_ids, json_ids)
        self.assertGreaterEqual(len(json_ids), 10)

    def test_evaluate_gates_runs_cleanly(self):
        text, code = bench.evaluate_gates()
        self.assertIn("b1-prototype-baseline", text)
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
