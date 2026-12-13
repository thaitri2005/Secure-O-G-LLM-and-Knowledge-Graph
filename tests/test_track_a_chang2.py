"""Focused unit tests for Track A Chặng 2 improvements:
1. Empty-column ruled continuation joins (table_join.align_empty_ruled_columns & plan_joins).
2. PDFium-only connected ruled table components and merged cell spans (source_grids._pdfium_ruled_components & pdfium_panels).
3. Evaluator multi-release QA/sidecars, section-aware diagnostic phrase recall, and c2/e1-* gate_metrics (eval_gold).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

from graph_builder.corpus import complex_grids, eval_gold, k1_config, source_grids, table_join

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("evaluate_track_a_ingestion", ROOT / "scripts/evaluate_track_a_ingestion.py")
CLI = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(CLI)


def _table_record(table_id: str, page: int, bbox: list[float], grid: list[list[str]], *, header_rows: int = 1) -> dict:
    num_rows = len(grid)
    num_cols = len(grid[0])
    cells = [{"r": r, "c": c, "row_span": 1, "col_span": 1, "text": grid[r][c], "is_header": r < header_rows}
             for r in range(num_rows) for c in range(num_cols)]
    headers = grid[0] if header_rows else [""] * num_cols
    rows_text = [table_join.row_text(headers if r >= header_rows else [""] * num_cols, grid[r])
                 for r in range(num_rows)]
    return {
        "table_id": table_id,
        "logical_id": table_id,
        "file_id": "f1",
        "doc_id": "d1",
        "pages": [page],
        "regions": [{"page": page, "bbox": bbox}],
        "num_rows": num_rows,
        "num_cols": num_cols,
        "header_rows": header_rows,
        "cells": cells,
        "grid": grid,
        "rows_text": rows_text,
        "source_ref": f"#/tables/{page}",
        "parts": [{"part": 0, "page": page, "bbox": bbox, "row_start": 0, "row_end": num_rows,
                   "header_rows": header_rows, "source_ref": f"#/tables/{page}",
                   "cell_sources": [{"r": r, "c": c, "page": page}
                                    for r in range(num_rows) for c in range(num_cols)]}],
    }


def _vertical_rulings(xs: list[float], top: float, bottom: float) -> list[list[float]]:
    rulings = [[x - 0.4, top, x + 0.4, bottom] for x in xs]
    rulings.append([xs[0], top - 0.4, xs[-1], top + 0.4])
    rulings.append([xs[0], bottom - 0.4, xs[-1], bottom + 0.4])
    return rulings


class EmptyRuledColumnJoinTests(unittest.TestCase):
    def setUp(self):
        self.options = k1_config.load_k1_config(ROOT / "configs/corpus/candidates/k1_demo_v3.json")["table_join"]
        self.edges = [50.0, 180.0, 260.0, 420.0]
        self.page1 = _table_record(
            "f1:t1", 1, [50.0, 420.0, 420.0, 720.0],
            [["Component", "Comment", "Top Depth (ft)"],
             ["Liner Hanger", "Set ok", "1,150.0"],
             ["Casing Joint", "", "1,190.5"]],
            header_rows=1,
        )
        self.page2 = _table_record(
            "f1:t2", 2, [50.2, 60.0, 419.8, 220.0],
            [["Float Collar", "3,410.0"],
             ["Guide Shoe", "3,452.5"]],
            header_rows=0,
        )
        self.layer1 = {
            "width": 612.0,
            "height": 792.0,
            "rotation": 0,
            "rulings": _vertical_rulings(self.edges, 420.0, 720.0),
            "words": [
                {"text": "Component", "bbox": [58.0, 430.0, 130.0, 442.0]},
                {"text": "Comment", "bbox": [190.0, 430.0, 245.0, 442.0]},
                {"text": "Top Depth (ft)", "bbox": [275.0, 430.0, 380.0, 442.0]},
                {"text": "Casing Joint", "bbox": [58.0, 700.0, 140.0, 712.0]},
                {"text": "1,190.5", "bbox": [345.0, 700.0, 405.0, 712.0]},
            ],
        }
        self.words_p2 = [
            {"text": "Float", "bbox": [58.0, 75.0, 92.0, 87.0]},
            {"text": "Collar", "bbox": [96.0, 75.0, 138.0, 87.0]},
            {"text": "3,410.0", "bbox": [345.0, 75.0, 405.0, 87.0]},
            {"text": "Guide", "bbox": [58.0, 145.0, 95.0, 157.0]},
            {"text": "Shoe", "bbox": [99.0, 145.0, 132.0, 157.0]},
            {"text": "3,452.5", "bbox": [345.0, 145.0, 405.0, 157.0]},
        ]
        self.layer2 = {
            "width": 612.0,
            "height": 792.0,
            "rotation": 0,
            "rulings": _vertical_rulings([50.2, 179.9, 260.2, 419.8], 60.0, 220.0),
            "words": list(self.words_p2),
        }

    def test_joins_continuation_when_empty_column_has_matching_rulings_and_zero_glyphs(self):
        layers = {1: self.layer1, 2: self.layer2}
        plan = table_join.plan_joins([self.page1, self.page2], lambda p: layers[p], 2, self.options)
        self.assertEqual(len(plan["decisions"]), 1)
        decision = plan["decisions"][0]
        self.assertEqual(decision["decision"], "joined")
        self.assertEqual(decision["evidence"]["empty_ruled_columns"], [1])
        merged_tables, absorbed, failures = table_join.apply_groups([self.page1, self.page2], plan, self.options)
        self.assertEqual(failures, [])
        self.assertIn("f1:t2", absorbed)
        self.assertEqual(len(merged_tables), 1)
        merged = merged_tables[0]
        self.assertEqual(merged["num_cols"], 3)
        self.assertEqual(merged["num_rows"], 5)
        self.assertEqual(merged["grid"][3], ["Float Collar", "", "3,410.0"])
        self.assertEqual(merged["grid"][4], ["Guide Shoe", "", "3,452.5"])

    def test_refuses_when_word_crosses_physical_column_divider(self):
        bad_layer2 = dict(self.layer2, words=[
            dict(self.words_p2[0], bbox=[165.0, 75.0, 198.0, 87.0]),  # crosses divider x=179.9
            *self.words_p2[1:],
        ])
        aligned = table_join.align_empty_ruled_columns(
            self.page1, self.page2, self.layer1, bad_layer2, self.options
        )
        self.assertIsNone(aligned)
        plan = table_join.plan_joins([self.page1, self.page2], lambda p: {1: self.layer1, 2: bad_layer2}[p], 2, self.options)
        self.assertEqual(plan["decisions"][0]["decision"], "separate")
        self.assertIn("column_count_differs", plan["decisions"][0]["reasons"])

    def test_refuses_when_vertical_rulings_do_not_match_page_one_columns(self):
        shifted_layer2 = dict(self.layer2, rulings=_vertical_rulings([50.2, 205.0, 419.8], 60.0, 220.0))
        aligned = table_join.align_empty_ruled_columns(
            self.page1, self.page2, self.layer1, shifted_layer2, self.options
        )
        self.assertIsNone(aligned)


class PdfiumRuledComponentsTests(unittest.TestCase):
    def _synthetic_page_layer(self) -> dict:
        rulings: list[list[float]] = []
        # Disconnected 2-col header box at top of page (y=30..65) with prose title text (no measurements)
        for y in (30.0, 65.0):
            rulings.append([40.0, y - 0.4, 540.0, y + 0.4])
        for x in (40.0, 280.0, 540.0):
            rulings.append([x - 0.4, 30.0, x + 0.4, 65.0])

        # Separate 4-col body table below (y=120..240) with double-line outer borders, inner cell-shading rects,
        # and a 2-row merged header: cols 0 and 1 span rows 0..2; cols 2..4 merge in row 0 ("Mud Properties")
        # and split in row 1 ("Density (ppg)" | "Viscosity (s)").
        xs = [40.0, 140.0, 260.0, 400.0, 540.0]
        ys = [120.0, 145.0, 170.0, 205.0, 240.0]
        # Outer & full horizontal lines (double-line top border at 120.0 and 121.4)
        for y in (120.0, 121.4, 170.0, 205.0, 240.0):
            rulings.append([40.0, y - 0.4, 540.0, y + 0.4])
        # Partial subheader horizontal line at y=145.0 only across cols 2..4 (x=260..540)
        rulings.append([260.0, 144.6, 540.0, 145.4])
        # Full-height verticals at x=40 (double line 40.0 & 41.2), 140, 260, 540
        for x in (40.0, 41.2, 140.0, 260.0, 540.0):
            rulings.append([x - 0.4, 120.0, x + 0.4, 240.0])
        # Partial vertical at x=400 starting at subheader y=145..240 (merged in row 0)
        rulings.append([399.6, 145.0, 400.4, 240.0])
        # Inner cell-shading filled rectangle that does not align with true grid lines (must be ignored)
        rulings.append([42.0, 172.0, 538.0, 196.0])

        words = [
            # Top header block (prose only, no numeric measurements)
            {"text": "DAILY", "bbox": [50.0, 42.0, 90.0, 54.0]},
            {"text": "DRILLING", "bbox": [95.0, 42.0, 155.0, 54.0]},
            {"text": "REPORT", "bbox": [295.0, 42.0, 350.0, 54.0]},
            # Body table merged headers
            {"text": "Date", "bbox": [55.0, 140.0, 88.0, 152.0]},
            {"text": "Depth (ft)", "bbox": [155.0, 140.0, 225.0, 152.0]},
            {"text": "Mud Properties", "bbox": [350.0, 127.0, 450.0, 139.0]},
            {"text": "Density (ppg)", "bbox": [280.0, 152.0, 370.0, 164.0]},
            {"text": "Viscosity (s)", "bbox": [420.0, 152.0, 510.0, 164.0]},
            # Body row 1
            {"text": "01-Aug", "bbox": [55.0, 182.0, 105.0, 194.0]},
            {"text": "4,500", "bbox": [155.0, 182.0, 195.0, 194.0]},
            {"text": "9.4", "bbox": [280.0, 182.0, 305.0, 194.0]},
            {"text": "42", "bbox": [420.0, 182.0, 440.0, 194.0]},
            # Body row 2
            {"text": "02-Aug", "bbox": [55.0, 217.0, 105.0, 229.0]},
            {"text": "5,120", "bbox": [155.0, 217.0, 195.0, 229.0]},
            {"text": "9.6", "bbox": [280.0, 217.0, 305.0, 229.0]},
            {"text": "45", "bbox": [420.0, 217.0, 440.0, 229.0]},
        ]
        return {
            "width": 612.0,
            "height": 792.0,
            "rotation": 0,
            "upright_turn": 0,
            "upright_for_pairing": False,
            "displayed_origin": True,
            "rulings": rulings,
            "words": words,
        }

    def test_splits_disconnected_components_clusters_double_borders_and_keeps_merged_spans(self):
        layer = self._synthetic_page_layer()
        comps = source_grids._pdfium_ruled_components(layer["rulings"])
        # Top 2x1 box has only 2 horizontal axes (<3), so only the 4-col body table qualifies as a grid component
        self.assertEqual(len(comps), 1)
        bbox, rects = comps[0]
        self.assertAlmostEqual(bbox[0], 40.6, delta=1.0)
        self.assertAlmostEqual(bbox[1], 120.7, delta=1.0)
        self.assertAlmostEqual(bbox[2], 540.0, delta=1.0)
        self.assertAlmostEqual(bbox[3], 240.0, delta=1.0)
        # 2 row-spanned headers + 1 col-spanned superheader + 2 subheaders + 2*4 body cells = 13 physical cells
        self.assertEqual(len(rects), 13)

        with mock.patch("graph_builder.corpus.text_layer.source_page", return_value=layer):
            panels = list(source_grids.pdfium_panels(Path("synthetic.pdf"), 1, allow_complex=True))
        self.assertEqual(len(panels), 1)
        panel = panels[0]
        self.assertEqual(panel["rule"], complex_grids.RULE)
        self.assertEqual(panel["header_rows"], 2)
        self.assertEqual(len(panel["grid"]), 4)
        self.assertEqual(len(panel["grid"][0]), 4)
        self.assertEqual(panel["grid"][2], ["01-Aug", "4,500", "9.4", "42"])
        self.assertEqual(panel["grid"][3], ["02-Aug", "5,120", "9.6", "45"])


class EvalGoldChang2Tests(unittest.TestCase):
    def _write_release(self, folder: Path, file_id: str, sha: str, pages: int, *,
                       tables: list, forms: list, chunks: list, identity: str, modes: dict | None = None) -> tuple[Path, str]:
        folder.mkdir(parents=True)
        files = [{"file_id": file_id, "sha256": sha, "page_count": pages, "doc_id": file_id,
                  "original_name": f"{file_id}.pdf"}]
        page_rows = [{"file_id": file_id, "page": p, "width": 612, "height": 792,
                      "mode": (modes or {}).get(p, "text"), "status": "ok"} for p in range(1, pages + 1)]
        for name, rows in (("files", files), ("pages", page_rows), ("tables", tables),
                           ("forms", forms), ("chunks", chunks), ("parents", [])):
            (folder / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        (folder / "manifest.json").write_text(json.dumps({"identity": identity, "held_back": []}), encoding="utf-8")
        sums_text = f"{sha}  files.jsonl\n"
        (folder / "SHA256SUMS").write_text(sums_text, encoding="utf-8")
        sums_sha = eval_gold.sha256_file(folder / "SHA256SUMS")
        return folder, sums_sha

    def test_multi_release_ledgers_sidecars_gate_metrics_and_section_phrase_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            sha1, sha2 = "a" * 64, "b" * 64
            raw_dir = base / "raw"
            raw_dir.mkdir()
            (raw_dir / "fa.pdf").write_bytes(b"%PDF-1.4 synthetic fa")
            (raw_dir / "fb.pdf").write_bytes(b"%PDF-1.4 synthetic fb")

            forms1 = [{
                "form_id": "fa:f1", "file_id": "fa", "page": 1, "text_layer_only": True,
                "verified": True, "method": "rimbase_template",
                "fields": [{"key": "Well ID:", "value": "AK-3", "key_bbox": [1, 1, 5, 5], "value_bbox": [6, 1, 9, 5]}],
            }]
            tables1 = [{
                "table_id": "fa:t1", "file_id": "fa", "pages": [2],
                "parts": [{"page": 2, "bbox": [0, 0, 50, 50], "row_start": 0, "row_end": 2, "source_ref": "#/tables/0"}],
                "grid": [["A", "B"], ["1", "2"]], "header_rows": 1, "num_rows": 2, "num_cols": 2,
                "join": {"status": "single"}, "regions": [{"page": 2, "bbox": [0, 0, 50, 50]}],
            }]
            chunks1 = [
                {"chunk_id": "fa:s1:c0", "file_id": "fa", "page": 1, "pages": [1],
                 "section": "Casing Record Summary",
                 "text": "Well ID: AK-3\n3 records not printed",
                 "table_id": None, "form_id": None, "quality": "review", "ocr": True,
                 "regions": [{"page": 1, "bbox": [0, 0, 10, 10]}]},
                {"chunk_id": "fa:t1:c0", "file_id": "fa", "page": 2, "pages": [2],
                 "text": "| A | B |", "table_id": "fa:t1", "form_id": None, "quality": "ok", "ocr": False,
                 "regions": [{"page": 2, "bbox": [0, 0, 50, 50]}]},
            ]
            rel1, sums1 = self._write_release(base / "rel1", "fa", sha1, 2, tables=tables1, forms=forms1,
                                              chunks=chunks1, identity="id-demo", modes={1: "ocr", 2: "text"})
            # rel2 has 2 pages; page 2 has 0 chunks and is explained by rel2's own QA ledger
            chunks2 = [{"chunk_id": "fb:s1:c0", "file_id": "fb", "page": 1, "pages": [1],
                        "text": "Page one text", "table_id": None, "form_id": None, "quality": "ok", "ocr": False,
                        "regions": [{"page": 1, "bbox": [0, 0, 10, 10]}]}]
            rel2, sums2 = self._write_release(base / "rel2", "fb", sha2, 2, tables=[], forms=[],
                                              chunks=chunks2, identity="id-local")

            ledger1 = base / "qa1" / "qa-ledger.json"
            ledger1.parent.mkdir()
            ledger1.write_text(json.dumps({
                "link": {"sha256sums_sha256": sums1, "manifest_identity": "id-demo"},
                "documents": [{"file_id": "fa", "pages": [], "tables": []}],
            }), encoding="utf-8")
            ledger2 = base / "qa2" / "qa-ledger.json"
            ledger2.parent.mkdir()
            ledger2.write_text(json.dumps({
                "link": {"sha256sums_sha256": sums2, "manifest_identity": "id-local"},
                "documents": [{"file_id": "fb", "pages": [{"page": 2, "signals": [
                    {"code": "PAGE_EMPTY_EXPLAINED_BY_EXCLUSION"}
                ]}], "tables": []}],
            }), encoding="utf-8")

            gold_doc = {
                "schema_version": "track_a_gold/1",
                "name": "chang2_synthetic",
                "frozen": "2026-12-13",
                "verification_policy": "test",
                "frames": {"bbox": "test"},
                "sources": {
                    "s1": {"original_name": "fa.pdf", "sha256": sha1, "in_demo_release": True,
                           "local_pdf": None, "purposes": ["gold"]},
                    "s2": {"original_name": "fb.pdf", "sha256": sha2, "in_demo_release": False,
                           "local_pdf": None, "purposes": ["gold"]},
                },
                "strata": {s: {"description": s, "status": "EVALUATED"} for s in eval_gold.STRATA},
                "cases": [
                    {
                        "case_id": "c-rimbase", "doc_id": "s1", "source_key": "s1", "page_numbers": [1],
                        "page_rotation": 0, "stratum": "rimbase_form", "kind": "form_kv", "tags": [],
                        "verification_status": "silver_reference",
                        "annotation_basis": "curator_values_verified_against_text_layer",
                        "reference_reader": "pdfium", "k1_reader_expected": "pdfium_text_layer",
                        "reference_source": eval_gold.derive_reference_source("pdfium", "pdfium_text_layer"),
                        "verification_caveat": "synthetic",
                        "source": {"file": "synthetic.json", "entry": "c-rimbase"},
                        "ground_truth": {"pairs": [{"key": "Well ID:", "value": "AK-3"}],
                                         "complete": True, "blanks_listed": False},
                    },
                    {
                        "case_id": "c-phrases", "doc_id": "s1", "source_key": "s1", "page_numbers": [1],
                        "page_rotation": 0, "stratum": "page_text", "kind": "page_phrases", "tags": [],
                        "verification_status": "silver_reference",
                        "annotation_basis": "external_manifest_method",
                        "reference_reader": "undocumented", "k1_reader_expected": "docling",
                        "reference_source": eval_gold.derive_reference_source("undocumented", "docling"),
                        "verification_caveat": "synthetic",
                        "source": {"file": "synthetic.json", "entry": "c-phrases"},
                        "ground_truth": {"phrases": [{"page": 1, "phrases": ["Well ID: AK-3", "Casing Record Summary"]}]},
                    },
                    {
                        "case_id": "c-local-phrases", "doc_id": "s2", "source_key": "s2", "page_numbers": [1],
                        "page_rotation": 0, "stratum": "page_text", "kind": "page_phrases", "tags": [],
                        "verification_status": "silver_reference",
                        "annotation_basis": "external_manifest_method",
                        "reference_reader": "undocumented", "k1_reader_expected": "docling",
                        "reference_source": eval_gold.derive_reference_source("undocumented", "docling"),
                        "verification_caveat": "synthetic",
                        "source": {"file": "synthetic.json", "entry": "c-local-phrases"},
                        "ground_truth": {"phrases": [{"page": 1, "phrases": ["Page one text"]}]},
                    },
                ],
            }
            gold_path = base / "gold.json"
            gold_path.write_text(json.dumps(gold_doc), encoding="utf-8")

            gates_path = base / "gates.json"
            gates_path.write_text(json.dumps({
                "schema_version": "track_a_gates/1",
                "gates": [
                    {"id": "c2-forms-kv-exact", "metric": "agg.demo_release.rimbase_form.kv_exact_f1",
                     "threshold": 1.0, "comparator": ">=", "blocking": True, "basis": "test"},
                    {"id": "e1-ocr-unverified", "metric": "uncertainty.e1.ocr_unverified",
                     "threshold": 1.0, "comparator": "==", "blocking": True, "basis": "test"},
                    {"id": "e1-truncated-source-print", "metric": "uncertainty.e1.truncated_source_print",
                     "threshold": 1.0, "comparator": "==", "blocking": True, "basis": "test"},
                    {"id": "e1-quality-review", "metric": "uncertainty.e1.quality_review",
                     "threshold": 1.0, "comparator": "==", "blocking": True, "basis": "test"},
                    {"id": "e1-rotated-source", "metric": "uncertainty.e1.rotated_source",
                     "threshold": 1.0, "comparator": "==", "blocking": True, "basis": "test"},
                ],
            }), encoding="utf-8")

            caveat_rows_rel1 = [
                {"record_type": "chunk", "record_id": "fa:s1:c0", "chunk_id": "fa:s1:c0",
                 "caveats": [{"tag": "ocr_unverified"}, {"tag": "truncated_source_print"}, {"tag": "quality_review"}]},
                {"record_type": "table", "record_id": "fa:t1", "table_id": "fa:t1",
                 "caveats": [{"tag": "rotated_source"}]},
                {"record_type": "chunk", "record_id": "fa:t1:c0", "chunk_id": "fa:t1:c0",
                 "caveats": [{"tag": "rotated_source"}]},
            ]
            fake_sidecars = types.ModuleType("graph_builder.corpus.sidecars")

            def _fake_load_sidecars(release_dir, side_dir):
                if Path(release_dir) == rel1 and Path(side_dir) == ledger1.parent:
                    return {"files": {"provenance_caveats.jsonl": caveat_rows_rel1},
                            "manifest": {"inputs": {"pdf_signals": "evaluated"}}}
                if Path(release_dir) == rel2 and Path(side_dir) == ledger2.parent:
                    return {"files": {"provenance_caveats.jsonl": []},
                            "manifest": {"inputs": {"pdf_signals": "evaluated"}}}
                return None

            fake_sidecars.load_verified_sidecars = _fake_load_sidecars

            def _fake_raw_pdf(raw, file_row):
                return raw / file_row["original_name"]

            def _fake_source_page(pdf, page_no, upright=False):
                return {
                    "upright_turn": 90 if (Path(pdf).name == "fa.pdf" and page_no == 2) else 0,
                    "words": [{"text": f"w{i}"} for i in range(25)],
                }

            out_json = base / "out" / "report.json"
            out_md = base / "out" / "report.md"
            with (mock.patch.dict(sys.modules, {"graph_builder.corpus.sidecars": fake_sidecars}),
                  mock.patch.object(eval_gold, "raw_pdf_path", side_effect=_fake_raw_pdf),
                  mock.patch("graph_builder.corpus.text_layer.source_document_cache",
                             side_effect=lambda _p: contextlib_null()),
                  mock.patch("graph_builder.corpus.text_layer.source_page", side_effect=_fake_source_page)):
                code = CLI.main([
                    "--gold", str(gold_path),
                    "--release", str(rel1),
                    "--release", str(rel2),
                    "--qa-ledger", str(ledger1),
                    "--qa-ledger", str(ledger2),
                    "--sidecars", str(ledger1.parent),
                    "--sidecars", str(ledger2.parent),
                    "--raw", str(raw_dir),
                    "--gates", str(gates_path),
                    "--out-json", str(out_json),
                    "--out-md", str(out_md),
                    "--quiet",
                ])

            self.assertEqual(code, 0)
            report = json.loads(out_json.read_text(encoding="utf-8"))

            # 1. Multi-release QA ledger explained rel2's empty page 2
            self.assertEqual(report["completeness"]["id-local"]["empty_pages"], 1)
            self.assertEqual(report["completeness"]["id-local"]["silent_empty_pages"], 0)
            self.assertEqual(report["completeness"]["id-local"]["explanation_basis"], "qa_ledger+raw_text_layer")

            # 2. Official phrase recall unchanged (1/2) while section-aware diagnostic reports 2/2
            phrase_case = next(c for c in report["cases"] if c["case_id"] == "c-phrases")
            self.assertEqual(phrase_case["metrics"]["recall"]["numerator"], 1)
            self.assertEqual(phrase_case["metrics"]["recall"]["denominator"], 2)
            self.assertEqual(phrase_case["metrics"]["recall_with_sections"]["numerator"], 2)
            self.assertEqual(phrase_case["metrics"]["recall_with_sections"]["denominator"], 2)
            self.assertEqual(phrase_case["metrics"]["missing_with_sections"], [])

            # 3. c2-forms-kv-exact and all four e1-* gates (including rotated_source) are MET (measured)
            gate_statuses = {g["id"]: g["status"] for g in report["gates"]}
            for gid in ("c2-forms-kv-exact", "e1-ocr-unverified", "e1-truncated-source-print",
                        "e1-quality-review", "e1-rotated-source"):
                self.assertEqual(gate_statuses[gid], "MET (measured)", gid)


class contextlib_null:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


if __name__ == "__main__":
    unittest.main()
