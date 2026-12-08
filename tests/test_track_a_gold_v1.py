"""WS1 data contract of configs/benchmarks/track_a_gold_v1.json (design 2.8 second bullet, addendum R3-3, R3-6, R3-7).

Offline and CPU-only. The real-release check (c) reads the release found by addendum B-5 order and is skipped with a
reason when none exists. The gate-id check moved to WS2 (addendum B-6).
"""
import ast
import csv
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from graph_builder.corpus import eval_gold
from test_repo_cleanliness import forbidden_matches

ROOT = Path(__file__).resolve().parents[1]
GOLD = ROOT / "configs/benchmarks/track_a_gold_v1.json"
SPEC = ROOT / "configs/benchmarks/track_a_gold_v1.spec.json"
BUILDER_PATH = ROOT / "scripts/build_track_a_gold.py"
_spec = importlib.util.spec_from_file_location("build_track_a_gold", BUILDER_PATH)
builder = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(builder)
BANNED = {"casing_tables", "ops_tables", "forms", "form_blocks", "k1_build", "k1_export", "table_join"}


def release_dir():
    """Addendum B-5 lookup order: env TRACK_A_K1_RELEASE, the read-only baseline copy, then demo-v2."""
    for candidate in (os.environ.get("TRACK_A_K1_RELEASE"), ROOT / "data/interim/k1-baseline-f2d7097",
                      ROOT / "data/interim/k1/demo-v2"):
        if candidate and (Path(candidate) / "manifest.json").is_file():
            return Path(candidate)
    return None


class ManifestContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gold = json.loads(GOLD.read_text(encoding="utf-8"))
        cls.cases = cls.gold["cases"]

    def test_schema_and_field_rules(self):
        loaded = eval_gold.load_gold(GOLD)  # raises InputError on any schema or rule violation
        self.assertEqual(len(loaded["cases"]), len(self.cases))

    def test_ids_unique_and_every_stratum_present(self):
        ids = [c["case_id"] for c in self.cases]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(self.gold["strata"]), set(eval_gold.STRATA))
        for name, stratum in self.gold["strata"].items():
            if stratum["status"] == "NOT EVALUATED":
                self.assertTrue(stratum["reason"], name)

    def test_r3_6_status_rule(self):
        for case in self.cases:
            if case["annotation_basis"] != "named_human_verification":
                self.assertEqual(case["verification_status"], "silver_reference", case["case_id"])
            if case["verification_status"] == "human_verified":
                self.assertEqual(case["annotation_basis"], "named_human_verification")
                self.assertEqual(case["reference_source"], "human_render")
                self.assertTrue(case["source"].get("verified_by"))
                self.assertTrue((ROOT / case["source"]["documented_in"]).is_file())
                self.assertTrue(eval_gold.verifier_documented(case["source"]["documented_in"],
                                                              case["source"]["verified_by"]), case["case_id"])
                self.assertTrue(case["verification_caveat"])
        if self.gold["named_verifier_search"]["human_verified_cases"] == 0:
            self.assertFalse([c for c in self.cases if c["verification_status"] == "human_verified"])

    def test_data_gold_cases_are_silver(self):
        for case in self.cases:
            if case["source"]["file"].startswith("data/gold/") and case["annotation_basis"] != "named_human_verification":
                self.assertEqual(case["verification_status"], "silver_reference", case["case_id"])

    def test_annotation_caveat_is_verbatim(self):
        for case in self.cases:
            if case["annotation_basis"] != "ai_assisted_single_annotator_ai_assisted_second_pass":
                continue
            records = {r["id"]: r for r in json.loads((ROOT / case["source"]["file"]).read_text(encoding="utf-8"))}
            record = records[case["source"]["entry"]]
            expected = " | ".join(s for s in (record.get("annotator"), record.get("review")) if s)
            self.assertEqual(case["verification_caveat"], expected)

    def test_data_gold_caveat_is_verbatim(self):
        """R3-6 caveat for data/gold cases: ``<annotator> | reviewed: <reviewed>`` from the cited record."""
        checked = 0
        for case in self.cases:
            if not case["source"]["file"].startswith("data/gold/"):
                continue
            document = json.loads((ROOT / case["source"]["file"]).read_text(encoding="utf-8"))
            if isinstance(document, list):  # tables index: one record per entry id
                record = next(r for r in document if r["id"] == case["source"]["entry"])
            else:  # page gold file: the file is the record
                record = document
            expected = f"{record['annotator']} | reviewed: {record['reviewed']}"
            if case.get("verification_status") == "human_verified" and " | human_review: " in case["verification_caveat"]:
                self.assertTrue(case["verification_caveat"].startswith(f"{expected} | human_review: "), case["case_id"])
            else:
                self.assertEqual(case["verification_caveat"], expected, case["case_id"])
            checked += 1
        self.assertGreater(checked, 0)

    def test_inlined_grids_equal_tracked_csvs(self):
        checked = 0
        for case in self.cases:
            csv_path = case["source"].get("csv")
            if not csv_path:
                continue
            path = ROOT / csv_path
            rows = [list(r) for r in csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig")))]
            self.assertEqual(case["source"]["csv_sha256"], builder.sha256_lf(path), case["case_id"])
            if case["kind"] == "table_grid":
                self.assertEqual(case["ground_truth"]["grid"], rows, case["case_id"])
                checked += 1
            else:
                self.assertEqual([[p.get("block", ""), p["key"], p["value"]] for p in case["ground_truth"]["pairs"]],
                                 rows[1:], case["case_id"])
        self.assertGreater(checked, 0)

    def test_no_private_paths_and_external_refs_hold_no_values(self):
        for case in self.cases:
            self.assertFalse(forbidden_matches(json.dumps(case)), case["case_id"])
            if "ground_truth_ref" in case:
                self.assertNotIn("ground_truth", case)

    def test_one_counted_case_per_scope(self):
        seen = set()
        for case in self.cases:
            if any(t.startswith("duplicate_page_of:") for t in case["tags"]):
                continue
            key = (case["source_key"], tuple(case["page_numbers"]), case["kind"], case.get("region"))
            self.assertNotIn(key, seen, case["case_id"])
            seen.add(key)

    def test_r3_3_page_phrases_have_no_table_markup(self):
        local = [c for c in self.cases if c["kind"] == "page_phrases" and "ground_truth" in c]
        self.assertEqual(len(local), 5)
        for case in local:
            for block in case["ground_truth"]["phrases"]:
                for phrase in block["phrases"]:
                    self.assertFalse(phrase.lstrip().startswith("|"), case["case_id"])
            self.assertIn("excluded_items", case)
            for item in case["excluded_items"]:
                self.assertIn(item["reason"], {"table_item_not_phrase", "checkbox_state_not_scored",
                                               "item_type_not_scored_v1", "not_in_reading_order"})

    def test_b_reader_rule(self):
        for case in self.cases:
            expected = eval_gold.derive_reference_source(case["reference_reader"], case["k1_reader_expected"])
            self.assertEqual(case["reference_source"], expected, case["case_id"])
            if case["reference_reader"] == "pdfium" and case["k1_reader_expected"] == "pdfium_text_layer":
                self.assertNotEqual(case["reference_source"], "independent_text_layer")
        readers = ["human_render", "render_transcription", "render_inspection", "pdfium", "pymupdf", "poppler", "ocr",
                   "undocumented"]
        for reader in readers:
            for k1 in ("pdfium_text_layer", "docling", "ocr", "mixed"):
                self.assertEqual(builder.derive_reference_source(reader, k1),
                                 eval_gold.derive_reference_source(reader, k1))
        self.assertEqual(eval_gold.derive_reference_source("poppler", "ocr"), "independent_reader")  # R3-11
        self.assertEqual(eval_gold.derive_reference_source("ocr", "docling"), "independent_reader")

    def test_d_rbac_holdout_sources_not_cited(self):
        cited = {c["source_key"] for c in self.cases}
        holdout = [k for k, s in self.gold["sources"].items() if s["purposes"] == ["rbac_holdout"]]
        self.assertEqual(len(holdout), 5)
        self.assertFalse(cited & set(holdout))

    def test_a_registry_coverage(self):
        rows = {r["file"]: r for r in self.gold["source_registry"]}
        own = {"track_a_gold_v1.json", "track_a_gold_v1.spec.json", "track_a_gold.schema.json",
               "track_a_judge.schema.json", "track_a_gates.schema.json", "track_a_eval_v1.json", "track_a_gates_v1.json"}
        files = [p for p in (ROOT / "configs/benchmarks").glob("*.json") if p.name not in own]
        files += [p for p in (ROOT / "data/gold/ingestion").rglob("*") if p.is_file()]
        files += [p for p in (ROOT / "explorations/ingestion/annotations").rglob("*") if p.is_file()]
        preserved = ROOT / "data/interim/preserved-benchmarks"
        if preserved.is_dir():
            files += list(preserved.glob("*.json"))
        for path in files:
            self.assertIn(path.relative_to(ROOT).as_posix(), rows)
        for row in rows.values():
            count = sum(1 for c in self.cases if row["file"] in {c["source"].get("file"), c["source"].get("csv"),
                                                                 (c.get("ground_truth_ref") or {}).get("file")})
            self.assertEqual(row["case_count"], count, row["file"])

    @unittest.skipUnless((ROOT / "data/interim/preserved-benchmarks").is_dir(),
                         "data/interim/preserved-benchmarks is absent (git-ignored); registry rows stay listed")
    def test_a_preserved_rows_present(self):
        rows = {r["file"] for r in self.gold["source_registry"]}
        for path in (ROOT / "data/interim/preserved-benchmarks").glob("*.json"):
            self.assertIn(path.relative_to(ROOT).as_posix(), rows)

    def test_check_without_raw_passes(self):
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONDONTWRITEBYTECODE="1")
        run = subprocess.run([sys.executable, str(BUILDER_PATH), "build", "--spec", str(SPEC), "--out", str(GOLD),
                              "--check"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
        self.assertEqual(run.returncode, 0, run.stderr[-2000:])
        self.assertIn("check ok", run.stdout)

    def test_c_p35_bbox_overlaps_casing_part(self):
        release = release_dir()
        if release is None:
            self.skipTest("no K1 release found (TRACK_A_K1_RELEASE, data/interim/k1-baseline-f2d7097, demo-v2)")
        case = next(c for c in self.cases if c["stratum"] == "rotated_table" and c["kind"] == "table_grid")
        loaded = eval_gold.Release(release, str(release))
        sha = self.gold["sources"][case["source_key"]]["sha256"]
        if sha not in loaded.by_sha:
            self.skipTest("the release does not contain the rotated-table source")
        cfg = eval_gold.load_config(None)
        table, score = eval_gold.match_table(loaded, loaded.by_sha[sha]["file_id"], case["page_numbers"],
                                             case["bbox"], cfg["match_min_overlap"])
        self.assertIsNotNone(table)
        self.assertGreaterEqual(score, cfg["match_min_overlap"])
        refs = [p["source_ref"] for p in table["parts"] if p["page"] == case["page_numbers"][0]]
        self.assertTrue(all(r.startswith("textlayer:casing") for r in refs), refs)


class BuilderIsolationTests(unittest.TestCase):
    def imported(self, path: Path) -> set[str]:
        names = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names |= {part for alias in node.names for part in alias.name.split(".")}
            elif isinstance(node, ast.ImportFrom):
                names |= set((node.module or "").split("."))
                names |= {alias.name for alias in node.names}
        return names

    def test_r3_7_no_extraction_module_imported(self):
        for path in (BUILDER_PATH, ROOT / "src/graph_builder/corpus/eval_gold.py"):
            self.assertFalse(self.imported(path) & BANNED, path.name)

    def test_branch_a_import_boundary(self):
        banned = BANNED | {"k1_config", "__main__", "report_context", "qa"}
        for path in (ROOT / "src/graph_builder/corpus/eval_metrics.py", ROOT / "src/graph_builder/corpus/eval_gold.py",
                     ROOT / "scripts/evaluate_track_a_ingestion.py", BUILDER_PATH,
                     ROOT / "scripts/build_track_a_eval_release.py"):
            self.assertFalse(self.imported(path) & banned, path.name)


def synthetic_table(table_id, page, bbox):
    return {"table_id": table_id, "pages": [page], "parts": [{"page": page, "bbox": bbox}]}


class MatchTableRankTests(unittest.TestCase):
    """WS1 deviation 1 (recorded for owner sign-off): overlap gate first, then highest IoU, then lower table number."""
    GOLD_BOX = [100, 100, 300, 300]

    def match(self, tables, candidates=None):
        release = SimpleNamespace(tables_on={("f1", 3): tables})
        return eval_gold.match_table(release, "f1", [3], self.GOLD_BOX, 0.5, candidates)

    def test_region_table_beats_page_wide_table_with_higher_overlap(self):
        page_wide = synthetic_table("f1:t1", 3, [0, 0, 600, 800])  # overlap 1.0, IoU 0.083
        region = synthetic_table("f1:t2", 3, [110, 100, 310, 300])  # overlap 0.95, IoU 0.905
        candidates = []
        table, score = self.match([page_wide, region], candidates)
        self.assertEqual(table["table_id"], "f1:t2")
        self.assertAlmostEqual(score, 0.95)
        by_id = {c["table_id"]: c for c in candidates}
        self.assertGreater(by_id["f1:t1"]["overlap"], by_id["f1:t2"]["overlap"])
        self.assertGreater(by_id["f1:t2"]["iou"], by_id["f1:t1"]["iou"])

    def test_gate_comes_before_iou(self):
        page_wide = synthetic_table("f1:t1", 3, [0, 0, 600, 800])  # passes the gate
        offset = synthetic_table("f1:t2", 3, [240, 100, 440, 300])  # overlap 0.3 < 0.5: never chosen
        table, _ = self.match([page_wide, offset])
        self.assertEqual(table["table_id"], "f1:t1")

    def test_no_table_passes_the_gate(self):
        table, best = self.match([synthetic_table("f1:t1", 3, [260, 100, 460, 300])])
        self.assertIsNone(table)
        self.assertAlmostEqual(best, 0.2)

    def test_equal_iou_prefers_lower_table_number(self):
        table, _ = self.match([synthetic_table("f1:t9", 3, [100, 100, 300, 300]),
                               synthetic_table("f1:t4", 3, [100, 100, 300, 300])])
        self.assertEqual(table["table_id"], "f1:t4")


VERIFIER = "Synthetic Verifier Name"  # occurs in this file, so this file can serve as a documented_in target


class FlipPathTests(unittest.TestCase):
    """Addendum R3-6 point 3: documented_in must be a repository file that names verified_by."""

    def case(self, documented_in, verified_by):
        return {"case_id": "syn-flip", "page_numbers": [1], "source_key": "s1", "reference_reader": "human_render",
                "k1_reader_expected": "docling", "reference_source": "human_render",
                "verification_status": "human_verified", "annotation_basis": "named_human_verification",
                "verification_caveat": "verified", "source": {"file": "x", "documented_in": documented_in,
                                                              "verified_by": verified_by}}

    def test_helper(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "notes.md").write_text("Checked by Jane Roe on 2026-11-30.", encoding="utf-8")
            self.assertTrue(eval_gold.verifier_documented("notes.md", "Jane Roe", repo))
            self.assertFalse(eval_gold.verifier_documented("notes.md", "John Doe", repo))
            self.assertFalse(eval_gold.verifier_documented("notes.md", "  ", repo))
            self.assertFalse(eval_gold.verifier_documented("missing.md", "Jane Roe", repo))
            self.assertFalse(eval_gold.verifier_documented("../notes.md", "Jane Roe", repo / "sub"))

    def test_case_rules_accept_named_and_reject_unnamed(self):
        here = Path(__file__).resolve().relative_to(ROOT).as_posix()
        eval_gold.check_case_rules([self.case(here, VERIFIER)], {"s1": {}}, "syn")
        with self.assertRaises(eval_gold.InputError) as raised:
            eval_gold.check_case_rules([self.case("configs/benchmarks/track_a_eval_v1.json", VERIFIER)],
                                       {"s1": {}}, "syn")
        self.assertIn("R3-6 point 3", str(raised.exception))

    def test_builder_override_requires_named_verifier(self):
        here = Path(__file__).resolve().relative_to(ROOT).as_posix()
        spec = {"annotation_classes": {"cls_a": {"annotation_basis": "ai_assisted_single_annotator_reviewer_unnamed"}},
                "verification_overrides": [{"source_class": "cls_a", "verified_by": VERIFIER, "documented_in": here}]}
        flipped = builder.Builder.cls(SimpleNamespace(spec=spec), "cls_a")
        self.assertEqual(flipped["annotation_basis"], "named_human_verification")
        spec["verification_overrides"][0]["documented_in"] = "configs/benchmarks/track_a_eval_v1.json"
        with self.assertRaises(builder.BuildError):
            builder.Builder.cls(SimpleNamespace(spec=spec), "cls_a")


def word(text, x0, y0, x1, y1, row):
    return {"text": text, "bbox": [x0, y0, x1, y1], "row": row}


SYNTHETIC_LAYER = {"words": [
    word("Item", 10, 10, 30, 18, 0), word("Length", 60, 10, 90, 18, 0), word("(ft)", 92, 10, 108, 18, 0),
    word("O.D.", 130, 10, 150, 18, 0),
    word("SHOE", 10, 25, 35, 33, 1), word("2.00", 80, 25, 100, 33, 1), word("6.000", 130, 25, 155, 33, 1),
    word("JOINT", 10, 40, 38, 48, 2), word("44.58", 78, 40, 100, 48, 2), word("5.500", 130, 40, 155, 48, 2)]}


class BandCheckTests(unittest.TestCase):
    CLIP = [0, 5, 170, 55]

    def test_value_in_its_band_passes(self):
        grid = [["Item", "Length (ft)", "O.D."], ["SHOE", "2.00", "6.000"], ["JOINT", "44.58", "5.500"]]
        matched = builder.verify_grid(SYNTHETIC_LAYER, self.CLIP, grid, 1, 2.0, "syn-case")
        self.assertIn([2, 1], [m["value_index"] for m in matched])

    def test_value_from_neighbouring_column_fails_naming_the_case(self):
        grid = [["Item", "Length (ft)", "O.D."], ["SHOE", "6.000", "6.000"], ["JOINT", "44.58", "5.500"]]
        with self.assertRaises(builder.BuildError) as raised:
            builder.verify_grid(SYNTHETIC_LAYER, self.CLIP, grid, 1, 2.0, "syn-case")
        self.assertIn("syn-case", str(raised.exception))
        self.assertIn("6.000", str(raised.exception))

    def test_value_from_neighbouring_row_fails(self):
        grid = [["Item", "Length (ft)", "O.D."], ["SHOE", "44.58", "6.000"], ["JOINT", "2.00", "5.500"]]
        with self.assertRaises(builder.BuildError):
            builder.verify_grid(SYNTHETIC_LAYER, self.CLIP, grid, 1, 2.0, "syn-case")

    def test_empty_spec_cell_with_printed_text_fails(self):
        grid = [["Item", "Length (ft)", "O.D."], ["SHOE", "2.00", ""], ["JOINT", "44.58", "5.500"]]
        with self.assertRaises(builder.BuildError):
            builder.verify_grid(SYNTHETIC_LAYER, self.CLIP, grid, 1, 2.0, "syn-case")

    def test_label_value_on_one_row(self):
        layer = {"words": [word("Well", 10, 10, 30, 18, 0), word("Cost", 32, 10, 50, 18, 0),
                           word("($):", 52, 10, 66, 18, 0), word("718,166", 120, 10, 150, 18, 0),
                           word("999", 120, 30, 140, 38, 1)]}
        self.assertEqual(len(builder.verify_right(layer, [0, 0, 200, 50], "Well Cost ($):", "718,166", 2.0, "c")), 1)
        with self.assertRaises(builder.BuildError):
            builder.verify_right(layer, [0, 0, 200, 50], "Well Cost ($):", "999", 2.0, "c")


if __name__ == "__main__":
    unittest.main()
