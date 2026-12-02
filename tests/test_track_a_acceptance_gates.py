"""ACCEPTANCE_CRITERIA.md and configs/benchmarks/track_a_gates_v1.json describe the same gates (WS2, addendum B-6)."""
from __future__ import annotations

import json
from pathlib import Path
import re
import unittest

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
DOCUMENT = ROOT / "docs/tracks/A-ingestion/ACCEPTANCE_CRITERIA.md"
GATES = ROOT / "configs/benchmarks/track_a_gates_v1.json"
SCHEMA = ROOT / "configs/benchmarks/track_a_gates.schema.json"
STATUSES = ("MET (measured", "NOT MET (measured", "NOT MEASURED", "MET (vacuous: ")


def gate_rows(text: str) -> list[list[str]]:
    """Rows of the gate table: the table rows of section "## 2. Gates" whose first cell is a backticked id."""
    section = text.split("\n## 2. Gates", 1)[1].split("\n## ", 1)[0]
    rows = []
    for line in section.splitlines():
        match = re.match(r"^\| `([^`]+)` \|", line)
        if match:
            rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
    return rows


class AcceptanceGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = DOCUMENT.read_text(encoding="utf-8")
        cls.gates = json.loads(GATES.read_text(encoding="utf-8"))
        cls.rows = gate_rows(cls.text)

    def test_gates_file_is_valid(self):
        Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8"))).validate(self.gates)
        ids = [gate["id"] for gate in self.gates["gates"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("PROPOSED", self.gates["status"])

    def test_every_document_gate_is_in_the_json_and_back(self):
        document_ids = [row[0].strip("`") for row in self.rows]
        self.assertTrue(document_ids)
        self.assertEqual(len(document_ids), len(set(document_ids)))
        self.assertEqual(set(document_ids), {gate["id"] for gate in self.gates["gates"]})

    def test_thresholds_and_kinds_agree(self):
        gates = {gate["id"]: gate for gate in self.gates["gates"]}
        for row in self.rows:
            gate = gates[row[0].strip("`")]
            self.assertEqual(row[2].replace(" ", ""), f"{gate['comparator']}{gate['threshold']}".replace(" ", ""), row[0])
            self.assertEqual(row[3].startswith("blocking"), gate["blocking"], row[0])

    def test_every_status_uses_the_allowed_words_and_none_claims_acceptance(self):
        for row in self.rows:
            self.assertTrue(row[-1].startswith(STATUSES), row)
        self.assertNotRegex(self.text, r"(?i)\bstatus:?\s*\**accepted\b")

    def test_uat_checklist_anchor_and_required_sections(self):
        self.assertIn('<a id="vpi-uat-checklist"></a>', self.text)
        for phrase in ("silver_reference", "not comparable", "version 0", "Preserved held-out benchmarks",
                       "upright turn is non-zero"):
            self.assertIn(phrase, self.text)


if __name__ == "__main__":
    unittest.main()
