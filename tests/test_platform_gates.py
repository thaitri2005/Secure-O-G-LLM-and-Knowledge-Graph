"""Track C's gates (plan R6): the gate file and the acceptance criteria name the same gates, gates are judged as
written, and the K1 version 1 rules of platform/validate_k1.py name each broken store rule. No service needed."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "platform"))

import validate_k1  # noqa: E402

GATES = json.loads((ROOT / "configs/benchmarks/track_c_gates_v1.json").read_text(encoding="utf-8"))
CRITERIA = (ROOT / "docs/tracks/C-storage/ACCEPTANCE_CRITERIA.md").read_text(encoding="utf-8")


class GateFileTests(unittest.TestCase):
    def test_the_criteria_and_the_gate_file_name_the_same_gates(self):
        in_file = {g["id"] for g in GATES["gates"]}
        in_doc = set(re.findall(r"^\| `(c\d+-[a-z0-9-]+)` \|", CRITERIA, flags=re.M))
        self.assertEqual(in_file, in_doc)

    def test_every_gate_is_well_formed(self):
        for g in GATES["gates"]:
            self.assertIn(g["kind"], ("blocking", "advisory"), g["id"])
            self.assertIn(g["op"], ("==", "<=", ">="), g["id"])
            self.assertIsInstance(g["threshold"], (int, float), g["id"])


class EvaluateTests(unittest.TestCase):
    def setUp(self):
        import gates
        self.gates = gates

    def test_met_not_met_and_not_measured(self):
        spec = {"gates": [{"id": "a", "kind": "blocking", "metric": "x", "op": "==", "threshold": 0},
                          {"id": "b", "kind": "blocking", "metric": "y", "op": "<=", "threshold": 10},
                          {"id": "c", "kind": "advisory", "metric": "z", "op": "==", "threshold": 0}]}
        out = self.gates.evaluate(spec, {"x": 0, "y": 11, "z": self.gates.NotMeasured("why")})
        self.assertEqual([r["status"] for r in out], ["MET", "NOT MET", "NOT MEASURED"])
        self.assertEqual(out[2]["reason"], "why")

    def test_a_scale_gate_needs_a_large_enough_scale(self):
        gate = {"id": "s", "kind": "advisory", "metric": "scale.read_chunks_s", "op": "<=", "threshold": 30,
                "min_scale": 50, "report": "no/such/report.json"}
        (out,) = self.gates.evaluate({"gates": [gate]}, {})
        self.assertEqual(out["status"], "NOT MEASURED")


def package() -> dict:
    """The smallest release store_rules accepts: one file, page, parent and chunk."""
    fid = "f62efbee00767a3e7"
    return {"files": [{"file_id": fid, "sha256": "62efbee00767a3e7" + "0" * 48, "page_count": 2}],
            "pages": [{"page_id": f"{fid}:p1", "file_id": fid, "page": 1, "status": "ok"}],
            "parents": [{"parent_id": f"{fid}:s1", "file_id": fid, "type": "section"}],
            "tables": [], "forms": [],
            "chunks": [{"chunk_id": f"{fid}:s1:c0", "parent_id": f"{fid}:s1", "file_id": fid, "child_index": 0,
                        "type": "text", "quality": "ok", "table_id": None, "form_id": None, "context": {}}]}


class StoreRuleTests(unittest.TestCase):
    def broken(self, change) -> list[str]:
        p = copy.deepcopy(package())
        change(p)
        return validate_k1.store_rules(p)

    def test_a_sound_release_passes(self):
        self.assertEqual(validate_k1.store_rules(package()), [])

    def test_each_broken_rule_is_named(self):
        cases = {
            "first 16 hex digits": lambda p: p["files"][0].update(sha256="0" * 64),
            "not <file_id>:p<page>": lambda p: p["pages"][0].update(page_id="f62efbee00767a3e7:p9"),
            "is not one of": lambda p: p["chunks"][0].update(quality="good"),
            "parent f62efbee00767a3e7:s2 is not in the release": lambda p: p["chunks"][0].update(parent_id="f62efbee00767a3e7:s2"),
            "not <parent_id>:c<child_index>": lambda p: p["chunks"][0].update(child_index=1),
            "table f62efbee00767a3e7:t1 is not in the release": lambda p: p["chunks"][0].update(table_id="f62efbee00767a3e7:t1"),
            "appears 2 times": lambda p: p["chunks"].append(dict(p["chunks"][0])),
            "file f0000000000000000 is not in the release": lambda p: p["parents"][0].update(file_id="f0000000000000000"),
            "specification 5.11": lambda p: p["parents"][0].update(parent_id="f62efbee00767a3e7:x1"),
            "no context object": lambda p: p["chunks"][0].update(context=None),
        }
        for words, change in cases.items():
            with self.subTest(words):
                self.assertTrue(any(words in problem for problem in self.broken(change)), self.broken(change))


if __name__ == "__main__":
    unittest.main()
