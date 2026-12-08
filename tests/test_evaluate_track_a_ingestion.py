"""WS1 evaluator integration on synthetic releases written by the test (design 2.8 third bullet, addendum R3-4, R3-6,
B-3). Offline, CPU-only, deterministic; everything is written to a TemporaryDirectory outside the repository."""
from collections import Counter, defaultdict
from decimal import Decimal
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys
import tempfile
import types
import unicodedata
import unittest
from unittest import mock

from graph_builder.corpus import eval_gold

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("evaluate_track_a_ingestion", ROOT / "scripts/evaluate_track_a_ingestion.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

SHA1, SHA2, SHA3 = "1" * 64, "2" * 64, "3" * 64
GRID = [["Depth", "Value"], ["100", "0.0"], ["200", "1.5"]]


def canonical(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                          .encode("utf-8")).hexdigest()


def case(case_id, source_key, pages, kind, truth, stratum="native_table", reader="render_transcription",
         k1="docling", status="silver_reference", basis="ai_assisted_single_annotator_reviewer_unnamed", **extra):
    item = {"case_id": case_id, "doc_id": source_key, "source_key": source_key, "page_numbers": pages,
            "page_rotation": 0, "stratum": stratum, "kind": kind, "tags": [], "verification_status": status,
            "annotation_basis": basis, "reference_reader": reader, "k1_reader_expected": k1,
            "reference_source": eval_gold.derive_reference_source(reader, k1), "verification_caveat": "synthetic",
            "source": {"file": "synthetic.json", "entry": case_id}}
    if truth is not None:
        item["ground_truth"] = truth
    item.update(extra)
    return item


def write_release(folder: Path, file_id: str, sha: str, pages: int, tables: list, forms: list, chunks: list,
                  modes=None) -> Path:
    folder.mkdir(parents=True)
    files = [{"file_id": file_id, "sha256": sha, "page_count": pages, "doc_id": file_id, "original_name": f"{file_id}.pdf"}]
    page_rows = [{"file_id": file_id, "page": p, "width": 612, "height": 792, "mode": (modes or {}).get(p, "text"),
                  "status": "ok"} for p in range(1, pages + 1)]
    for name, rows in (("files", files), ("pages", page_rows), ("tables", tables), ("forms", forms), ("chunks", chunks),
                       ("parents", [])):
        (folder / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    (folder / "manifest.json").write_text(json.dumps({"identity": hashlib.sha256(sha.encode()).hexdigest(),
                                                      "held_back": []}), encoding="utf-8")
    (folder / "SHA256SUMS").write_text(f"{sha}  files.jsonl\n", encoding="utf-8")
    return folder


def table(file_id, number, pages, parts, grid, header_rows=1, join="single"):
    return {"table_id": f"{file_id}:t{number}", "file_id": file_id, "pages": pages, "parts": parts, "grid": grid,
            "header_rows": header_rows, "num_rows": len(grid), "num_cols": len(grid[0]), "join": {"status": join},
            "regions": [{"page": p["page"], "bbox": p["bbox"]} for p in parts]}


def chunk(file_id, ident, page, text, table_id=None, form_id=None, quality="ok", ocr=False):
    return {"chunk_id": f"{file_id}:{ident}", "file_id": file_id, "page": page, "pages": [page], "text": text,
            "table_id": table_id, "form_id": form_id, "quality": quality, "ocr": ocr,
            "regions": [{"page": page, "bbox": [0, 0, 10, 10]}]}


class Fixture:
    def __init__(self, base: Path):
        self.base = base
        ref_items = [{"page": 1, "row": "100", "column": "Value", "value": "0.0"}]
        self.ref_file = base / "preserved.json"
        self.ref_file.write_text(json.dumps({"documents": [{"table_cells": ref_items}]}), encoding="utf-8")
        f1, f2 = "fa", "fb"
        t1 = table(f1, 1, [1], [{"page": 1, "bbox": [0, 0, 100, 50], "row_start": 0, "row_end": 3,
                                 "source_ref": "#/tables/0"}], [row[:] for row in GRID])
        t1["grid"][1][1] = "8.0"  # the 0.0 -> 8.0 corruption must be caught
        t2 = table(f1, 2, [1, 2], [{"page": 1, "bbox": [0, 60, 100, 100], "row_start": 0, "row_end": 2,
                                    "source_ref": "textlayer:casing:p1:1"},
                                   {"page": 2, "bbox": [0, 0, 100, 40], "row_start": 2, "row_end": 4,
                                    "source_ref": "textlayer:casing:p2:1"}],
                   [["Item", "Qty"], ["A", "1"], ["B", "2"], ["C", "3"]], join="joined")
        forms = [{"form_id": f"{f1}:f1", "file_id": f1, "page": 1, "text_layer_only": True, "verified": True,
                  "method": "rimbase_template", "fields": [{"key": "Well ID:", "value": "AK-3",
                                                            "key_bbox": [1, 1, 5, 5], "value_bbox": [6, 1, 9, 5]},
                                                           {"key": "Cost ($):", "value": "---"}]},
                 {"form_id": f"{f1}:f2", "file_id": f1, "page": 2, "text_layer_only": True, "verified": False,
                  "method": "generic", "fields": [{"key": "Note:", "value": "x"}]}]
        chunks = [chunk(f1, "t1:c0", 1, "| Depth | Value |", table_id=f"{f1}:t1", quality="review"),
                  chunk(f1, "s1:c0", 1, "Daily Drilling Report Well ID: AK-3"),
                  chunk(f1, "t2:c0", 2, "| Item | Qty |", table_id=f"{f1}:t2"),
                  chunk(f1, "f2:c0", 2, "Note: x", form_id=f"{f1}:f2", quality="review")]
        self.release1 = write_release(base / "rel1", f1, SHA1, 3, [t1, t2], forms, chunks)
        t3 = table(f2, 1, [1], [{"page": 1, "bbox": [0, 0, 100, 50], "row_start": 0, "row_end": 3,
                                 "source_ref": "#/tables/0"}], [row[:] for row in GRID])
        self.release2 = write_release(base / "rel2", f2, SHA2, 1, [t3], [], [chunk(f2, "t1:c0", 1, "x", f"{f2}:t1")])
        truth = {"header_rows": 1, "num_rows": 3, "num_cols": 2, "grid": GRID}
        cases = [
            case("c-grid", "s1", [1], "table_grid", truth, bbox=[0, 0, 100, 50]),
            case("c-grid-hv", "s1", [2], "table_grid", {"header_rows": 1, "num_rows": 3, "num_cols": 2,
                                                         "grid": [["Item", "Qty"], ["B", "2"], ["C", "3"]]},
                 stratum="multipage_table", reader="human_render", k1="pdfium_text_layer", status="human_verified",
                 basis="named_human_verification", bbox=[0, 0, 100, 40],
                 source={"file": "synthetic.json", "entry": "hv", "verified_by": "Test Person",
                         # R3-6 point 3: a repository file that names the verifier (this file contains the name)
                         "documented_in": "tests/test_evaluate_track_a_ingestion.py"}),
            case("c-missing", "s1", [3], "table_grid", truth, bbox=[0, 0, 100, 50]),
            case("c-second", "s2", [1], "table_grid", truth, bbox=[0, 0, 100, 50]),
            case("c-absent", "s3", [1], "table_grid", truth, bbox=[0, 0, 100, 50]),
            case("c-join", "s1", [1, 2], "table_join", {"pages": [1, 2], "expected": "joined"},
                 stratum="multipage_table", reader="render_inspection",
                 basis="visual_inspection_viewer_undocumented"),
            case("c-form", "s1", [1], "form_kv", {"pairs": [{"key": "Well ID:", "value": "AK-3"},
                                                            {"key": "Cost ($):", "value": "---", "masked": True}],
                                                  "complete": False, "blanks_listed": False},
                 stratum="cost_sensitive", reader="pdfium", k1="pdfium_text_layer",
                 basis="curator_values_verified_against_text_layer"),
            case("c-phrase", "s1", [1], "page_phrases", {"phrases": [{"page": 1, "phrases": ["Well ID: AK-3",
                                                                                           "Not printed here"]}]},
                 stratum="page_text", reader="undocumented", basis="external_manifest_method"),
            case("x-ok", "s1", [1], "keyed_cells", None, reader="undocumented", basis="external_manifest_method",
                 region="a", tags=["holdout", "cohort:test"],
                 ground_truth_ref={"file": str(self.ref_file), "pointer": "/documents/0/table_cells",
                                   "filter": {"page": 1}, "adapter": "preserved_table_cells/1",
                                   "sha256": canonical(ref_items)}),
            case("x-bad", "s1", [1], "keyed_cells", None, reader="undocumented", basis="external_manifest_method",
                 region="b", ground_truth_ref={"file": str(self.ref_file), "pointer": "/documents/0/table_cells",
                                               "filter": {"page": 1}, "adapter": "preserved_table_cells/1",
                                               "sha256": "0" * 64}),
            case("x-gone", "s1", [1], "keyed_cells", None, reader="undocumented", basis="external_manifest_method",
                 region="c", ground_truth_ref={"file": str(base / "absent.json"), "pointer": "/x",
                                               "adapter": "preserved_phrases/1", "sha256": "0" * 64}),
        ]
        sources = {key: {"original_name": f"{key}.pdf", "sha256": sha, "in_demo_release": key == "s1",
                         "local_pdf": None, "purposes": ["gold"]} for key, sha in (("s1", SHA1), ("s2", SHA2), ("s3", SHA3))}
        self.gold_doc = {"schema_version": "track_a_gold/1", "name": "synthetic_gold", "frozen": "2026-11-30",
                         "verification_policy": "test", "frames": {"bbox": "test"}, "sources": sources,
                         "strata": {s: {"description": s, "status": "EVALUATED"} for s in eval_gold.STRATA},
                         "cases": cases}
        self.gold = base / "gold.json"
        self.gold.write_text(json.dumps(self.gold_doc), encoding="utf-8")

    def run(self, *extra, out="out"):
        out_dir = self.base / out
        argv = ["--gold", str(self.gold), "--release", str(self.release1), "--release", str(self.release2),
                "--out-json", str(out_dir / "report.json"), "--out-md", str(out_dir / "report.md"), "--quiet", *extra]
        code = cli.main(argv)
        report = json.loads((out_dir / "report.json").read_text(encoding="utf-8")) if (out_dir / "report.json").is_file() else None
        markdown = (out_dir / "report.md").read_text(encoding="utf-8") if (out_dir / "report.md").is_file() else ""
        return code, report, markdown


class EvaluatorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fx = Fixture(Path(self.tmp.name))
        self.addCleanup(self.tmp.cleanup)

    def by_id(self, report):
        return {c["case_id"]: c for c in report["cases"]}

    def test_resolution_groups_and_reasons(self):
        code, report, _ = self.fx.run()
        self.assertEqual(code, 0)
        cases = self.by_id(report)
        self.assertEqual(cases["c-grid"]["group"], "demo_release")
        self.assertEqual(cases["c-second"]["group"], "local_not_in_demo")
        self.assertEqual(cases["c-second"]["status"], "EVALUATED")
        self.assertEqual(cases["c-absent"]["status"], "NOT_IN_RELEASE")
        self.assertEqual(cases["c-missing"]["reason"], "TABLE_NOT_FOUND")
        self.assertTrue(cases["c-missing"]["defective"])
        self.assertEqual(cases["x-ok"]["status"], "EVALUATED")
        self.assertEqual(cases["x-ok"]["metrics"]["outcomes"], {"value_mismatch": 1})  # adapter output scored
        self.assertEqual(cases["x-bad"]["reason"], "NOT_EVALUATED: reference_digest_mismatch")
        self.assertEqual(cases["x-gone"]["reason"], "NOT_EVALUATED: reference_file_absent")
        self.assertEqual(report["releases"][0]["package_status"], "PACKAGE_INVALID")  # synthetic: still evaluated

    def test_shared_profile_keeps_release_cases_and_coverage_separate(self):
        source = self.fx.release1 / "manifest.json"
        (self.fx.release2 / source.name).write_bytes(source.read_bytes())
        caveats = {"rows": [{"file_id": "fa", "caveats": [{"tag": "unclaimed_source_grid",
                    "evidence": {"page": 3, "bbox": [0, 0, 100, 50]}}]}]}
        with mock.patch.object(eval_gold, "load_caveats", return_value=(caveats, "VERIFIED")):
            code, report, _ = self.fx.run()
        self.assertEqual(code, 0)
        first, second = report["releases"]
        self.assertEqual(first["identity"], second["identity"])
        self.assertNotEqual(first["report_key"], second["report_key"])
        self.assertEqual(set(report["completeness"]), {first["report_key"], second["report_key"]})
        cases = self.by_id(report)
        self.assertEqual(cases["c-second"]["release"], second["report_key"])
        self.assertFalse(cases["c-second"]["flagged_review"])
        self.assertTrue(cases["c-missing"]["flagged_review"])

    def test_zero_to_eight_and_other_scores(self):
        _, report, _ = self.fx.run()
        cases = self.by_id(report)
        self.assertEqual(cases["c-grid"]["metrics"]["numeric"]["outcomes"]["value_mismatch"], 1)
        self.assertTrue(cases["c-grid"]["defective"])
        self.assertTrue(cases["c-grid"]["flagged_review"])
        self.assertEqual(cases["c-grid-hv"]["matched"]["restricted_to_parts"], [2])
        self.assertFalse(cases["c-grid-hv"]["defective"])
        self.assertTrue(cases["c-join"]["metrics"]["correct"])
        self.assertEqual(cases["c-form"]["metrics"]["outcomes"], {"exact": 1, "masked_ok": 1})
        self.assertEqual(cases["c-phrase"]["metrics"]["recall"]["numerator"], 1)

    def test_reader_change_rederives_basis(self):
        _, report, _ = self.fx.run()
        changed = {c["case_id"]: c for c in report["k1_reader_changed"]}
        self.assertNotIn("c-grid", changed)
        self.assertEqual(self.by_id(report)["c-join"]["actual_reader"], "mixed")
        self.assertIn("c-join", changed)
        self.assertEqual(changed["c-join"]["reference_source"], "render_inspection")

    def test_identical_report_across_runs(self):
        self.fx.run(out="same")
        first = (self.fx.base / "same/report.json").read_bytes()
        self.fx.run(out="same")  # the same command line (it is recorded in the report) gives the same bytes
        self.assertEqual(first, (self.fx.base / "same/report.json").read_bytes())
        self.assertNotIn(b"timestamp", first)

    def test_markdown_groups_and_not_evaluated_rows(self):
        _, report, markdown = self.fx.run()
        for group in eval_gold.GROUPS:
            self.assertIn(f"## {group}", markdown)
        self.assertIn("NOT EVALUATED (NOT_EVALUATED: reference_digest_mismatch x1, NOT_EVALUATED: "
                      "reference_file_absent x1)", markdown)
        self.assertIn("| 1/2 |", markdown)  # local_not_in_demo: one case NOT_IN_RELEASE
        self.assertEqual(report["coverage"]["not_in_release"], 1)
        self.assertIn("## Strata without evaluated cases", markdown)
        self.assertIn("ocr_scan: NOT EVALUATED", markdown)

    def test_r3_6_accuracy_wording(self):
        _, report, markdown = self.fx.run()
        silver_rows = [line for line in markdown.splitlines() if line.startswith("| ") and "| silver_reference |" in line]
        self.assertTrue(silver_rows)
        for line in markdown.splitlines():
            if "accuracy" in line and "| silver_reference |" in line:
                self.assertIn("vs silver reference", line)
        human = [line for line in markdown.splitlines() if "| human_verified |" in line and line.startswith("| demo")]
        self.assertTrue(any("| accuracy |" in line for line in human))
        for line in markdown.splitlines():  # nowhere else may plain 'accuracy' appear for silver data
            if "accuracy" in line and "| human_verified |" not in line:
                self.assertTrue("vs silver reference" in line or "plain 'accuracy'" in line, line)

    def test_calibration_without_human_cases(self):
        self.fx.gold_doc["cases"] = [c for c in self.fx.gold_doc["cases"] if c["verification_status"] != "human_verified"]
        self.fx.gold.write_text(json.dumps(self.fx.gold_doc), encoding="utf-8")
        judge = self.fx.base / "judge.json"
        judge.write_text(json.dumps({"schema_version": "track_a_judge/1", "judge": {"name": "j1", "kind": "model",
                                                                                     "params_b": 7.0},
                                     "gold": {"name": "synthetic_gold", "sha256": eval_gold.sha256_lf(self.fx.gold)},
                                     "verdicts": [{"case_id": "c-grid", "verdict": "defective"}]}), encoding="utf-8")
        code, report, markdown = self.fx.run("--judge", str(judge))
        self.assertEqual(code, 0)
        rows = [r for r in report["judges"] if r["judge"] == "j1"]
        self.assertEqual(rows[0]["status"], eval_gold.NO_HUMAN)
        self.assertEqual(rows[1]["label"], "calibration vs silver reference")
        self.assertEqual(rows[1]["result"]["kappa"]["abstained"], 6)
        self.assertIn(eval_gold.NO_HUMAN, markdown)

    def test_judge_errors_exit_2(self):
        for verdicts in ([{"case_id": "nope", "verdict": "ok"}],
                         [{"case_id": "c-grid", "verdict": "ok"}, {"case_id": "c-grid", "verdict": "ok"}]):
            judge = self.fx.base / "judge.json"
            judge.write_text(json.dumps({"schema_version": "track_a_judge/1", "judge": {"name": "j", "kind": "human"},
                                         "gold": {"name": "g", "sha256": "0" * 64}, "verdicts": verdicts}),
                             encoding="utf-8")
            code, report, _ = self.fx.run("--judge", str(judge), out="judge-err")
            self.assertEqual(code, 2)
            self.assertIsNone(report)

    def test_ledger_link_mismatch(self):
        ledger = self.fx.base / "qa" / "qa-ledger.json"
        ledger.parent.mkdir()
        ledger.write_text(json.dumps({"link": {"sha256sums_sha256": "0" * 64, "manifest_identity": "x"},
                                      "documents": []}), encoding="utf-8")
        with mock.patch.object(eval_gold, "load_caveats", return_value=(None, "NOT_EVALUATED: test")):
            _, report, _ = self.fx.run("--qa-ledger", str(ledger))
        self.assertEqual(report["qa_ledger"]["status"], "ledger_mismatch")
        self.assertEqual(report["judges"][0]["reason"], "ledger_mismatch")

    def test_sidecar_consumer_paths(self):
        side = self.fx.base / "side"
        side.mkdir()
        fake = types.ModuleType("graph_builder.corpus.sidecars")
        fake.load_verified_sidecars = lambda release, directory: None  # consumer check failed (e.g. manifest mismatch)
        with mock.patch.dict(sys.modules, {"graph_builder.corpus.sidecars": fake}):
            _, report, _ = self.fx.run("--sidecars", str(side))
        self.assertEqual(report["sidecars"], "UNUSED: sidecar consumer check failed")
        unc = next(iter(report["uncertainty"].values()))
        self.assertEqual(unc["e1"]["status"], "NOT MEASURED")
        rows = [{"chunk_id": "fa:t1:c0", "caveats": [{"tag": "quality_review"}]}]
        fake.load_verified_sidecars = lambda release, directory: {"files": {"provenance_caveats.jsonl": rows},
                                                                  "manifest": {"inputs": {"pdf_signals": "not_evaluated"}}}
        with mock.patch.dict(sys.modules, {"graph_builder.corpus.sidecars": fake}):
            _, report, _ = self.fx.run("--sidecars", str(side), out="side2")
        e1 = report["uncertainty"][next(iter(report["uncertainty"]))]["e1"]
        self.assertEqual((e1["quality_review"]["numerator"], e1["quality_review"]["denominator"]), (1, 2))
        self.assertEqual(e1["rotated_source"]["status"], "NOT MEASURED")
        with mock.patch.dict(sys.modules, {"graph_builder.corpus.sidecars": None}):  # import fails
            _, report, _ = self.fx.run("--sidecars", str(side), out="side3")
        self.assertEqual(report["sidecars"], "NOT_EVALUATED: sidecar consumer unavailable")

    def test_gates(self):
        gates = self.fx.base / "gates.json"
        gates.write_text(json.dumps({"schema_version": "track_a_gates/1", "gates": [
            {"id": "a-gap", "metric": "completeness.page_count_gap", "threshold": 0, "comparator": "==",
             "blocking": True, "basis": "test"},
            {"id": "b-num", "metric": "agg.demo_release.native_table.numeric_exact", "threshold": 1, "comparator": ">=",
             "blocking": True, "basis": "test"},
            {"id": "e4", "metric": "missing.metric", "threshold": 0.5, "comparator": ">=", "blocking": False,
             "basis": "test"}]}), encoding="utf-8")
        code, report, markdown = self.fx.run("--gates", str(gates))
        self.assertEqual(code, 1)
        status = {g["id"]: g["status"] for g in report["gates"]}
        self.assertEqual(status, {"a-gap": "MET (measured)", "b-num": "NOT MET (measured)", "e4": "NOT MEASURED"})
        self.assertIn("## Gates", markdown)

    def test_invalid_inputs_exit_2(self):
        code, _, _ = self.fx.run("--out-json", str(self.fx.release1 / "report.json"), out="inside")
        self.assertEqual(code, 2)
        broken = self.fx.base / "norelease"
        broken.mkdir()
        self.assertEqual(cli.main(["--gold", str(self.fx.gold), "--release", str(broken), "--quiet",
                                   "--out-json", str(self.fx.base / "x.json"), "--out-md", str(self.fx.base / "x.md")]), 2)
        self.assertFalse((self.fx.base / "x.json").exists())
        bad = json.loads(self.fx.gold.read_text(encoding="utf-8"))
        bad["cases"][0]["reference_source"] = "independent_text_layer"  # violates the reader rule
        self.fx.gold.write_text(json.dumps(bad), encoding="utf-8")
        self.assertEqual(self.fx.run(out="bad")[0], 2)

    def test_overlay_must_be_git_ignored(self):
        tracked = ROOT / "configs/benchmarks/track_a_eval_v1.json"
        with self.assertRaises(eval_gold.InputError) as raised:
            eval_gold.overlay_ignored(tracked)
        self.assertIn("git-ignored", str(raised.exception))
        self.assertEqual(eval_gold.overlay_ignored(self.fx.base / "overlay.json"), "outside_repository")

    def test_human_verified_needs_named_verifier(self):
        doc = json.loads(self.fx.gold.read_text(encoding="utf-8"))
        hv = next(c for c in doc["cases"] if c["verification_status"] == "human_verified")
        del hv["source"]["verified_by"]
        self.fx.gold.write_text(json.dumps(doc), encoding="utf-8")
        with self.assertRaises(eval_gold.InputError):
            eval_gold.load_gold(self.fx.gold)


# ---- R3-4: the score_table rule of scripts/score_track_a_validation.py, copied (that script imports
# graph_builder.corpus.qa.handoff at module level, which Branch A must not import). Source: score_track_a_validation.py
# lines 18-39 (UNIT, PRINTED_MARKS, normalize, normalize_cell), 66-71 (overlaps_reference) and 73-139 (score_table),
# HEAD f2d7097; only the correct-cell counting part is kept.
PRINTED_MARKS = str.maketrans({"–": "-", "—": "-", "−": "-", "‘": "'", "’": "'", "“": '"', "”": '"'})


def _normalize(text):
    value = unicodedata.normalize("NFKC", text).casefold().translate(PRINTED_MARKS)
    value = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", value)
    value = re.sub(r"\s*([-/])\s*", r"\1", value)
    return " ".join(value.split())


def _normalize_cell(text):
    value = _normalize(text)
    if re.fullmatch(r"\d{1,2}:\d\d", value):
        hours, minutes = value.split(":")
        return f"{int(hours)}:{minutes}"
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", value):
        return str(Decimal(value).normalize())
    return value


def _overlaps_reference(box, expected):
    width = max(0, min(box[2], expected[2]) - max(box[0], expected[0]))
    height = max(0, min(box[3], expected[3]) - max(box[1], expected[1]))
    return (width >= .60 * (box[2] - box[0]) and height >= .60 * (box[3] - box[1])
            and height >= .20 * (expected[3] - expected[1]))


def original_correct_cells(reference, tables):
    observed_rows = []
    for tab in tables:
        if tab["doc_id"] != reference["doc_id"] or reference["page"] not in tab["pages"]:
            continue
        parts = [p for p in tab["parts"] if p["page"] == reference["page"] and _overlaps_reference(p["bbox"], reference["bbox"])]
        if not parts:
            continue
        header_count = tab["header_rows"]
        indices = sorted({i for p in parts for i in range(max(header_count, p["row_start"]), p["row_end"])})
        observed_rows.extend(tab["grid"][i] for i in indices if any(map(_normalize_cell, tab["grid"][i])))
    key_column = reference["key_col"]
    positions = reference["positions"]
    key_position = positions[key_column][0]
    expected_rows = {_normalize_cell(row[key_column]): row for row in reference["rows"]}
    by_key = defaultdict(list)
    for row in observed_rows:
        if len(row) > key_position:
            by_key[_normalize_cell(row[key_position])].append(row)
    counts = Counter()
    for key, expected in expected_rows.items():
        matches = by_key.get(key, ())
        actual = matches[0] if len(matches) == 1 else []
        for value, (position, _label) in zip(expected, positions, strict=True):
            received = actual[position] if position < len(actual) else ""
            if actual and _normalize_cell(value) == _normalize_cell(received):
                counts["correct_cells"] += 1
    return counts["correct_cells"]


class ValidationReferenceAdapterTests(unittest.TestCase):
    def test_r3_4_adapter_matches_the_original_scorer(self):
        reference = {"doc_id": "d", "page": 1, "name": "casing", "key_col": 0, "bbox": [0, 0, 100, 50],
                     "positions": [[0, "Type"], [2, "OD"], [3, "Depth"]],
                     "rows": [["Conductor", "20", "80"], ["Surface", "13.375", "1,000"]]}
        grid = [["Type", "Note", "OD (in)", "Depth (ft)"], ["Conductor", "x", "20", "80"],
                ["Surface", "y", "13.375", "999"]]
        k1_table = {"doc_id": "d", "table_id": "f:t1", "pages": [1], "header_rows": 1, "grid": grid,
                    "parts": [{"page": 1, "bbox": [0, 0, 100, 50], "row_start": 0, "row_end": 3}]}
        original = original_correct_cells(reference, [k1_table])
        truth = eval_gold.adapt("validation_reference/1", reference, {"case_id": "x", "page_numbers": [1]})
        self.assertEqual(truth["key_column_index"], 0)
        self.assertEqual({c["column_index"] for c in truth["cells"]}, {2, 3})
        from graph_builder.corpus import eval_metrics
        scored = eval_metrics.keyed_cell_scores(truth["cells"], [{"grid": grid, "header_rows": 1}],
                                                key_column_index=truth["key_column_index"])
        key_cells = len(reference["rows"])  # the original also counts each row's key cell as correct
        self.assertEqual(scored["exact"]["numerator"] + key_cells, original)
        self.assertEqual(original, 5)

    def test_probe_adapter(self):
        probes = [{"kind": "field", "label": "RPT DATE", "value": "1/6/21"}, {"kind": "phrase", "label": "",
                                                                             "value": "POOH WITH BHA"},
                  {"kind": "field", "label": "X", "value": None}]
        truth = eval_gold.adapt("validation_reference/1", probes, {"case_id": "x", "page_numbers": [3]})
        self.assertEqual(truth, {"phrases": [{"page": 3, "phrases": ["RPT DATE 1/6/21", "POOH WITH BHA"]}]})


if __name__ == "__main__":
    unittest.main()
