"""Unit tests for per-case human gold verification, workbench generation, and review write-back."""
from __future__ import annotations

import copy
import csv
import importlib.util
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from graph_builder.corpus import eval_gold

ROOT = Path(__file__).resolve().parents[1]


def _load_script(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


builder_mod = _load_script("build_track_a_gold", "scripts/build_track_a_gold.py")
apply_mod = _load_script("apply_human_gold_review", "scripts/apply_human_gold_review.py")


class HumanGoldReviewTests(unittest.TestCase):
    def test_word_boundary_verifier_rejects_substring_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "review.md").write_text("Project location: Vietnam.", encoding="utf-8")
            self.assertFalse(eval_gold.verifier_documented("review.md", "Nam", repo))
            (repo / "review.md").write_text("Verified by: Tran Quang Khai on 2026-12-02.", encoding="utf-8")
            self.assertTrue(eval_gold.verifier_documented("review.md", "Tran Quang Khai", repo))

    def test_per_case_override_flips_only_approved_case_and_updates_count(self):
        existing = json.loads((ROOT / "configs/benchmarks/track_a_gold_v1.json").read_text(encoding="utf-8"))
        target_id = "an-akutan-daily-header-1"
        b = builder_mod.Builder(ROOT / "configs/benchmarks/track_a_gold_v1.spec.json", None, existing)
        b.spec["case_verification_overrides"] = [{
            "case_id": target_id,
            "verified_by": "Khai",
            "documented_in": "docs/tracks/A-ingestion/README.md",
            "note": "checked against PDF render",
        }]
        manifest = b.build()
        builder_mod.validate_manifest(manifest)
        eval_gold.check_case_rules(manifest["cases"], manifest["sources"], "test-manifest")
        human = [c for c in manifest["cases"] if c["verification_status"] == "human_verified"]
        self.assertEqual([c["case_id"] for c in human], [target_id])
        self.assertEqual(manifest["named_verifier_search"]["human_verified_cases"], 1)
        self.assertEqual(human[0]["reference_source"], "human_render")
        self.assertIn("checked against PDF render", human[0]["verification_caveat"])

    def test_apply_ground_truth_edit_writes_csv_and_syncs_form_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            csv_rel = "explorations/ingestion/gold/forms/f1.csv"
            man_rel = "explorations/ingestion/annotations/development/forms/forms.json"
            (repo / csv_rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / man_rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / csv_rel).write_text("block,key,value\nwell,Well:,AK-3\n", encoding="utf-8")
            (repo / man_rel).write_text(json.dumps([{
                "id": "f1",
                "pairs": [{"block": "well", "key": "Well:", "value": "AK-3"}],
            }]), encoding="utf-8")
            case = {
                "case_id": "an-f1",
                "kind": "form_kv",
                "source": {"file": man_rel, "entry": "f1", "csv": csv_rel},
            }
            new_truth = {"pairs": [{"block": "well", "key": "Well:", "value": "AK-3 Corrected"}],
                         "complete": False, "blanks_listed": True}
            apply_mod.apply_ground_truth_edit(case, new_truth, {}, {}, root=repo)
            rows = list(csv.reader(io.StringIO((repo / csv_rel).read_text(encoding="utf-8"))))
            self.assertEqual(rows, [["block", "key", "value"], ["well", "Well:", "AK-3 Corrected"]])
            records = json.loads((repo / man_rel).read_text(encoding="utf-8"))
            self.assertEqual(records[0]["pairs"][0]["value"], "AK-3 Corrected")

    def test_apply_ground_truth_edit_updates_page_phrases_and_spec_join(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            page_rel = "data/gold/ingestion/pages/p2.json"
            (repo / page_rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / page_rel).write_text(json.dumps({
                "doc_id": "d1", "page": 2,
                "reading_order": ["#/texts/1", "#/tables/1"],
                "items": [
                    {"id": "#/texts/1", "type": "text", "text": "Old text"},
                    {"id": "#/tables/1", "type": "table", "text": "|a|b|"},
                ],
            }), encoding="utf-8")
            case = {"case_id": "pg-1", "kind": "page_phrases", "source": {"file": page_rel}}
            apply_mod.apply_ground_truth_edit(
                case,
                {"phrases": [{"page": 2, "phrases": ["Updated text", "Added text"]}]},
                {},
                {"phrase_item_types": ["text", "section_header"]},
                root=repo,
            )
            saved = json.loads((repo / page_rel).read_text(encoding="utf-8"))
            texts = [it["text"] for it in saved["items"] if it["type"] == "text"]
            self.assertEqual(texts, ["Updated text", "Added text"])
            # Table item stayed untouched
            self.assertEqual([it["id"] for it in saved["items"] if it["type"] == "table"], ["#/tables/1"])

            # Join edit in spec
            spec = {"log_joins": [{"source_key": "eowr_56_32", "pairs": [{"pages": [8, 9], "expected": "joined"}]}]}
            join_case = {"case_id": "jn-1", "kind": "table_join", "source_key": "eowr_56_32",
                         "source": {"file": "docs/tracks/A-ingestion/log.md"}}
            apply_mod.apply_ground_truth_edit(join_case, {"pages": [8, 9], "expected": "separate"}, spec, {}, root=repo)
            self.assertEqual(spec["log_joins"][0]["pairs"][0]["expected"], "separate")


if __name__ == "__main__":
    unittest.main()
