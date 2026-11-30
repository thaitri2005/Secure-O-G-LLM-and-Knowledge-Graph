"""Regression tests for Track A multi-page tables, 90/180/270 rotations, pypdfium2 fallbacks and silent-error fixes."""
from __future__ import annotations

import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parent)]

from docling_core.types.doc import TableCell

from graph_builder.corpus.document_evidence import source_document_type
from graph_builder.corpus.forms import extract_auto, load_template
from graph_builder.corpus.k1_build import map_children
from graph_builder.corpus.k1_config import load_k1_config
from graph_builder.corpus.k1_export import pdf_readers
from graph_builder.corpus.report_context import report_context_fallback
from graph_builder.corpus.section_context import band_lines, classify_sections
from graph_builder.corpus.source_grids import repair_document as repair_source_grids
from graph_builder.corpus.table_join import apply_groups, plan_joins
from graph_builder.corpus.text_layer import physical_box, source_page
from graph_builder.ingestion.tables import table_markdown
from test_corpus_k1 import FID, corpus_chunk
from test_corpus_section_context import PATTERNS, text_pdf
from test_corpus_table_join import HEADER, OPTIONS, body, layer, pair, table, words_for
from test_table_markdown_spans import cell, make_table


def ruled_pdf(path: Path, grid: list[list[str]], *, rotate: int = 0, width: int = 420, height: int = 300) -> Path:
    """Create a minimal vector-ruled PDF without PyMuPDF so pypdfium2 fallbacks are tested in any environment."""
    xs = [30 + 110 * c for c in range(len(grid[0]) + 1)]
    ys_top = [40 + 28 * r for r in range(len(grid) + 1)]
    ys = [height - y for y in ys_top]
    ops = []
    for x in xs:
        ops.append(f"{x} {ys[-1]} m {x} {ys[0]} l S\n")
    for y in ys:
        ops.append(f"{xs[0]} {y} m {xs[-1]} {y} l S\n")
    for r, row in enumerate(grid):
        baseline = height - (ys_top[r] + 19)
        for c, value in enumerate(row):
            if value:
                escaped = value.replace("(", "\\(").replace(")", "\\)")
                ops.append(f"BT /F1 10 Tf {xs[c] + 6} {baseline} Td ({escaped}) Tj ET\n")
    content = "".join(ops).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [5 0 R] /Count 1 >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"endstream",
        (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] /Rotate {rotate} "
         f"/Resources << /Font << /F1 3 0 R >> >> /Contents 4 0 R >>").encode("latin-1"),
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for idx, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{idx} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(bytes(out))
    return path


class MultiPageTableEnhancementTests(unittest.TestCase):
    def test_stacked_header_split_across_rows_differently_still_joins(self) -> None:
        head_a = [["Survey", "", "Coordinates", "Coordinates"], ["Type", "Measured Depth", "N-S (ft)", "E-W (ft)"]]
        head_b = [["Survey", "Measured", "Coordinates", "Coordinates"], ["Type", "Depth", "N-S (ft)", "E-W (ft)"]]
        rows_a = [["MWD", str(100 * i), "10.0", "20.0"] for i in range(1, 7)]
        rows_b = [["MWD", str(100 * i), "15.0", "25.0"] for i in range(7, 11)]
        a = table(1, 1, head_a + rows_a, 2, 580.0)
        b = table(2, 2, head_b + rows_b, 2, 70.0)
        flat_words = ["Survey Type", "Measured Depth", "Coordinates N-S (ft)", "Coordinates E-W (ft)"]
        layers = {
            1: layer(words_for([flat_words] + rows_a, 580.0)),
            2: layer(words_for([flat_words] + rows_b, 70.0)),
        }
        result = plan_joins([a, b], layers.__getitem__, 2, OPTIONS)
        self.assertEqual(result["decisions"][0]["decision"], "joined")
        self.assertEqual(result["decisions"][0]["dropped_header_rows"], 2)
        joined, _, failures = apply_groups([a, b], result, OPTIONS)
        self.assertEqual(failures, [])
        self.assertEqual(len(joined), 1)
        self.assertEqual(joined[0]["num_rows"], 2 + len(rows_a) + len(rows_b))

    def test_missing_b_header_flag_and_overcounted_a_header_rows_join_when_pdf_repeats_header(self) -> None:
        a, b, layers = pair(header_a=1, header_b=0)
        result = plan_joins([a, b], layers.__getitem__, 2, OPTIONS)
        self.assertEqual(result["decisions"][0]["decision"], "joined")
        self.assertEqual(result["decisions"][0]["dropped_header_rows"], 1)

        over_a, zero_b, over_layers = pair(header_a=2, header_b=0)
        result_over = plan_joins([over_a, zero_b], over_layers.__getitem__, 2, OPTIONS)
        self.assertEqual(result_over["decisions"][0]["decision"], "joined")
        self.assertEqual(result_over["decisions"][0]["dropped_header_rows"], 1)

    def test_polluted_first_page_header_joins_clean_continuation_header(self) -> None:
        head_a = [["NPT Code", "Rpt No", "Report Date Field: Hot", "Hours", "End MD"]]
        head_b = [["NPT Code", "Rpt No", "Report Date", "Hours", "End MD"]]
        rows_a = [["WAIT", str(i), "13-Aug-16", "2.00", str(100 * i)] for i in range(1, 7)]
        rows_b = [["KICK", str(i), "23-Aug-16", "1.50", str(100 * i)] for i in range(7, 10)]
        a = table(1, 1, head_a + rows_a, 1, 590.0)
        b = table(2, 2, head_b + rows_b, 1, 70.0)
        layers = {1: layer(words_for(head_a + rows_a, 590.0, column=100.0)),
                  2: layer(words_for(head_b + rows_b, 70.0, column=100.0))}
        result = plan_joins([a, b], layers.__getitem__, 2, OPTIONS)
        self.assertEqual(result["decisions"][0]["decision"], "joined")
        self.assertEqual(result["decisions"][0]["dropped_header_rows"], 1)

    def test_three_page_chain_with_headerless_middle_page_propagates_anchor_header(self) -> None:
        header = ["Step", "Measured Depth", "Remarks"]
        rows_1 = [[str(i), str(100 * i), "ok"] for i in range(1, 8)]
        rows_2 = [[str(i), str(100 * i), "ok"] for i in range(8, 46)]
        rows_3 = [header] + [[str(i), str(100 * i), "ok"] for i in range(46, 50)]
        t1 = table(1, 1, [header] + rows_1, 1, 590.0)
        t2 = table(2, 2, rows_2, 0, 70.0)
        t2["regions"] = [{"page": 2, "bbox": [50.0, 70.0, 500.0, 720.0]}]
        t3 = table(3, 3, rows_3, 1, 70.0)
        t3["regions"] = [{"page": 3, "bbox": [50.0, 70.0, 500.0, 160.0]}]
        layers = {
            1: layer(words_for([header] + rows_1, 590.0)),
            2: layer(words_for(rows_2, 70.0, step=15.0)),
            3: layer(words_for(rows_3, 70.0)),
        }
        ctx = {"well": "56-32", "report_date": "2026-05-01"}
        result = plan_joins([t1, t2, t3], layers.__getitem__, 3, OPTIONS, report_contexts={1: ctx, 2: ctx, 3: ctx})
        joined, absorbed, failures = apply_groups([t1, t2, t3], result, OPTIONS)
        self.assertEqual(failures, [])
        self.assertEqual(len(joined), 1)
        self.assertEqual(joined[0]["pages"], [1, 2, 3])
        self.assertEqual(len(absorbed), 2)

    def test_ruled_proof_joins_under_source_proof_and_uncertain_marks_are_preserved(self) -> None:
        options = copy.deepcopy(OPTIONS)
        options["continuity"]["require_source_proof"] = True
        a, b, layers = pair()
        # Without rulings or well context, stays uncertain AND marks both tables as uncertain (not silently 'single').
        unruled = plan_joins([a, b], layers.__getitem__, 2, options)
        tables_unruled, _, _ = apply_groups([a, b], unruled, options)
        self.assertEqual(tables_unruled[0]["join"]["status"], "uncertain")
        # With matching physical vertical rulings on both pages, source proof succeeds.
        rulings = [[50.0, 60.0, 50.5, 730.0], [200.0, 60.0, 200.5, 730.0],
                   [350.0, 60.0, 350.5, 730.0], [500.0, 60.0, 500.5, 730.0]]
        layers[1]["rulings"] = rulings
        layers[2]["rulings"] = rulings
        ruled = plan_joins([a, b], layers.__getitem__, 2, options)
        self.assertEqual(ruled["decisions"][0]["decision"], "joined")
        self.assertIn("ruled_header_continuation", ruled["decisions"][0]["reasons"])
        # Per-row segmented vertical borders (14 pt tall each, as exported by Word/report writers) also corroborate.
        segmented = [[x, float(y), x + 0.5, float(y + 14)] for x in (50.0, 200.0, 350.0, 500.0) for y in range(60, 720, 15)]
        layers[1]["rulings"] = segmented
        layers[2]["rulings"] = segmented
        ruled_seg = plan_joins([a, b], layers.__getitem__, 2, options)
        self.assertEqual(ruled_seg["decisions"][0]["decision"], "joined")
        self.assertIn("ruled_header_continuation", ruled_seg["decisions"][0]["reasons"])

    def test_default_k1_config_supports_textlayer_sources_and_all_quarter_rotations(self) -> None:
        cfg = load_k1_config()
        self.assertEqual(cfg["table_join"]["sources"], ["docling", "textlayer"])
        self.assertEqual(cfg["table_join"]["rotations"], [0, 90, 180, 270])


class RotationAndPdfiumFallbackTests(unittest.TestCase):
    def test_upright_source_page_and_physical_box_roundtrip_for_90_180_270(self) -> None:
        grid = [["Stage", "Pressure", "Status"], ["1", "1500", "OK"], ["2", "1620", "OK"]]
        with tempfile.TemporaryDirectory() as folder:
            for angle in (90, 180, 270):
                pdf = ruled_pdf(Path(folder) / f"rot-{angle}.pdf", grid, rotate=angle)
                upright_layer = source_page(pdf, 1, upright=True, displayed_origin=True)
                displayed_layer = source_page(pdf, 1, upright=False, displayed_origin=True)
                self.assertTrue(upright_layer["upright_for_pairing"], angle)
                texts = [w["text"] for w in upright_layer["words"]]
                self.assertIn("Pressure", texts, angle)
                sample_box = upright_layer["words"][0]["bbox"]
                mapped = physical_box(sample_box, upright_layer)
                self.assertTrue(0 <= mapped[0] < mapped[2] <= displayed_layer["width"] + 1, (angle, mapped))
                self.assertTrue(0 <= mapped[1] < mapped[3] <= displayed_layer["height"] + 1, (angle, mapped))

    def test_document_evidence_and_pdf_readers_work_without_pymupdf_and_on_rotated_pages(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            pdf = text_pdf(Path(folder) / "eowr-rot.pdf", [[(50, 760, "End of Well Report")]], rotate=270)
            with patch.dict("sys.modules", {"pymupdf": None}):
                dtype, source = source_document_type(pdf, [{"page": 1, "mode": "text"}], "other")
                readers = pdf_readers(load_k1_config())
            self.assertEqual((dtype, source), ("eowr", "pdf_title"))
            self.assertIn("pdfium", readers)

    def test_pdfium_source_grid_fallback_recovers_ruled_table_on_hybrid_rotated_page(self) -> None:
        grid = [["Interval", "Depth", "Pressure"], ["Top", "120", "450 psi"], ["Base", "380", "910 psi"]]
        with tempfile.TemporaryDirectory() as folder:
            pdf = ruled_pdf(Path(folder) / "hybrid-270.pdf", grid, rotate=270)
            chunks = [{"pages": [1], "page": 1, "table_id": None, "type": "text",
                       "text": "Intro.", "section": "Drilling", "section_path": ["Drilling"]}]
            with patch.dict("sys.modules", {"pymupdf": None}):
                out_chunks, out_tables, findings = repair_source_grids(
                    pdf, [{"page": 1, "mode": "hybrid", "rotation": 270}], chunks, [], "doc",
                    1500, lambda: {}, allow_complex=True,
                )
            self.assertEqual(len(out_tables), 1)
            self.assertEqual(out_tables[0]["grid"], grid)
            self.assertEqual(findings[0]["action"], "recovered")
            self.assertTrue(out_chunks[1].get("_k1_added"))

    def test_report_context_fallback_resolves_rotated_daily_report_page(self) -> None:
        lines = [[(40, 760, "Well ID: AK-3"), (40, 740, "Report For: 2026-08-19"), (40, 500, "Operations Summary")]]
        with tempfile.TemporaryDirectory() as folder:
            pdf = text_pdf(Path(folder) / "daily-270.pdf", lines, rotate=270)
            resolved = report_context_fallback(pdf, [{"page": 1, "mode": "text", "rotation": 270}], [1])
            self.assertEqual(resolved, {1: {"well": "AK-3", "report_date": "2026-08-19"}})


class SilentErrorAndIdStabilityTests(unittest.TestCase):
    def test_span_once_keyed_keeps_spanned_group_header_when_docling_under_counts_header_rows(self) -> None:
        # Row 0 has 'Coordinates' spanning cols 1..2; row 1 has col 0 header=False so _count_header_rows == 1 while table_views == 2.
        cells = [
            cell(0, 0, "MD", header=True),
            cell(0, 1, "Coordinates", cols=2, header=True),
            TableCell(text="ft", start_row_offset_idx=1, end_row_offset_idx=2,
                      start_col_offset_idx=0, end_col_offset_idx=1, column_header=False),
            cell(1, 1, "N-S", header=True),
            cell(1, 2, "E-W", header=True),
            cell(2, 0, "100"),
            cell(2, 1, "12.4"),
            cell(2, 2, "-3.1"),
        ]
        document, tbl = make_table(cells, 3, 3)
        rendered = table_markdown(tbl, document, "span_once_keyed")
        header_line = rendered.splitlines()[0]
        self.assertEqual(header_line.count("Coordinates"), 2, rendered)

    def test_added_k1_table_does_not_shift_section_parent_ids(self) -> None:
        base_chunks = [
            corpus_chunk("First paragraph.", section="Ops", section_path=["Ops"]),
            corpus_chunk("Second paragraph.", section="Ops", section_path=["Ops"]),
            corpus_chunk("Next section.", section="Mud", section_path=["Mud"]),
        ]
        before, _ = map_children(FID, "doc", "eowr", base_chunks, [], [], {})
        added_table = dict(table_id=f"{FID}:t1", logical_id="doc#source_grids-p1-1", pages=[1])
        with_added = [
            base_chunks[0],
            corpus_chunk("| A | B |\n|---|---|\n| 1 | 2 |", type="table", table_id="doc#source_grids-p1-1",
                         row_start=1, row_end=2, _k1_added=True),
            base_chunks[1],
            base_chunks[2],
        ]
        after, _ = map_children(FID, "doc", "eowr", with_added, [added_table], [], {})
        self.assertEqual([c["chunk_id"] for c in before],
                         [c["chunk_id"] for c in after if c["type"] == "text"])
        self.assertTrue(all("_k1_added" not in c for c in after))

    def test_section_context_drops_page_stamps_and_colon_dates_and_records_unreadable_pages(self) -> None:
        found = classify_sections(
            ["Final Page 12 of 16", "Page 3 / 10", "Issued: 29 April 2019", "Casing Program"],
            set(), PATTERNS,
        )
        self.assertEqual(found, {
            "Final Page 12 of 16": "page_stamp",
            "Page 3 / 10": "page_stamp",
            "Issued: 29 April 2019": "report_date",
        })
        with tempfile.TemporaryDirectory() as folder:
            pdf = text_pdf(Path(folder) / "one.pdf", [[(50, 700, "Body")]])
            unreadable: dict[int, str] = {}
            band_lines(pdf, [1, 99], {"header_band_page_height": 0.1, "footer_band_page_height": 0.1,
                                      "min_pages": 3, "min_page_share": 0.3}, unreadable=unreadable)
            self.assertIn(99, unreadable)

    def test_form_blocks_on_empty_header_template_page_marks_block_only_to_keep_form_ids_stable(self) -> None:
        template = load_template()
        blocks = load_k1_config()["form_blocks"]
        labels = list(template["labels"])[:18]
        rows = [[(30, 770 - 12 * (i // 3) + 0, f"{lbl}") for i, lbl in enumerate(labels[:3])]]
        # Build a page that matches >= 40% template labels + 'Operations Summary' with empty header values, plus 1 block pair
        page_items = []
        for idx, lbl in enumerate(labels):
            col, row = idx % 3, idx // 3
            page_items.append((30 + 185 * col, 770 - 14 * row, lbl))
        page_items.append((220, 480, "Operations Summary"))
        page_items.append((40, 200, "Sky Condition:"))
        page_items.append((130, 200, "Clear"))
        with tempfile.TemporaryDirectory() as folder:
            pdf = text_pdf(Path(folder) / "form.pdf", [page_items])
            without_blocks = extract_auto(pdf, 1, template, 0.4, False, None, [])
            findings: list[dict] = []
            with_blocks = extract_auto(pdf, 1, template, 0.4, False, blocks, findings)
            if without_blocks is None and with_blocks is not None:
                self.assertTrue(any(item.get("block_only") for item in findings), findings)

    def test_source_document_cache_reuses_layers_and_raw_texts_identically(self) -> None:
        from graph_builder.corpus.report_context import pdf_page_texts
        from graph_builder.corpus.text_layer import source_document_cache, source_page

        with tempfile.TemporaryDirectory() as folder:
            pdf = text_pdf(Path(folder) / "cache.pdf", [
                [(40, 740, "Well ID: AK-3"), (40, 700, "Report For 24-Aug-16")],
                [(40, 740, "Second page line")],
            ])
            uncached_u = source_page(pdf, 1, upright=True)
            uncached_p = source_page(pdf, 1, upright=False)
            uncached_d = source_page(pdf, 1, displayed_origin=True)
            uncached_texts = pdf_page_texts(pdf, [1, 2])
            with source_document_cache(pdf):
                cached_u = source_page(pdf, 1, upright=True)
                cached_p = source_page(pdf, 1, upright=False)
                cached_d = source_page(pdf, 1, displayed_origin=True)
                cached_o = source_page(pdf, 1, displayed_origin=True, rotation_override=0)
                cached_texts = pdf_page_texts(pdf, [1, 2])
            self.assertEqual(cached_u, uncached_u)
            self.assertEqual(cached_p, uncached_p)
            self.assertEqual(cached_d, uncached_d)
            self.assertEqual(cached_o, uncached_d)
            self.assertEqual(cached_texts, uncached_texts)

    def test_has_grid_drawings_matches_line_rect_and_closepath_rules(self) -> None:
        from types import SimpleNamespace
        from graph_builder.corpus.complex_grids import has_grid_drawings

        pt = lambda x, y: SimpleNamespace(x=x, y=y)
        self.assertFalse(has_grid_drawings([]))
        self.assertFalse(has_grid_drawings([{"items": [("c", pt(0, 0), pt(5, 5), pt(9, 9), pt(12, 12))]}]))
        self.assertFalse(has_grid_drawings([{"items": [("l", pt(0, 0), pt(100, 0)), ("l", pt(0, 10), pt(100, 10))]}]))
        self.assertTrue(has_grid_drawings([{"items": [("re", SimpleNamespace(x0=0, y0=0, x1=50, y1=20))]}]))
        self.assertTrue(has_grid_drawings([
            {"items": [("l", pt(0, 0), pt(100, 0)), ("l", pt(100, 0), pt(100, 20)), ("l", pt(100, 20), pt(0, 20))],
             "closePath": True},
        ]))

    def test_rotated_casing_component_table_recovers_upright_without_schema_drift_or_id_shift(self) -> None:
        try:
            import pymupdf
        except ImportError:
            self.skipTest("PyMuPDF not available")
        from docling_core.types.doc import BoundingBox, CoordOrigin, DoclingDocument, TableCell, TableData
        from docling_core.types.doc.document import ProvenanceItem
        from graph_builder.corpus.casing_tables import read_page, repair_document, trim_compound, printed_tokens
        from graph_builder.corpus.k1_build import logical_tables
        from graph_builder.corpus.text_layer import source_page

        with tempfile.TemporaryDirectory() as folder:
            pdf_path = Path(folder) / "rotated_casing.pdf"
            with pymupdf.open() as pdf:
                # Create upright 612x792 layout and set /Rotate 270 directly (sideways display, just like 68-32 p35)
                up = pdf.new_page(width=612, height=792)
                up.insert_text((140, 86), "Casing Information Report", fontsize=11)
                up.insert_text((265, 126), "Casing Information", fontsize=10)
                up.insert_text((82, 168), "Well Section: INT1", fontsize=9)
                up.insert_text((252, 290), "String Component Details", fontsize=10)
                edges = [72, 116, 183, 238, 278, 316, 377, 423, 477, 540]
                for y in (295, 309, 321, 333):
                    shape = up.new_shape()
                    shape.draw_line((edges[0], y), (edges[-1], y))
                    shape.finish(width=0.8)
                    shape.commit()
                for y0, y1 in ((309, 321), (321, 333)):
                    for x in edges[1:-1]:
                        shape = up.new_shape()
                        shape.draw_line((x, y0), (x, y1))
                        shape.finish(width=0.8)
                        shape.commit()
                headers = ["No. Items", "Item Type", "Length (ft)", "O.D.(ins)", "I.D. (ins)",
                           "Weight (lbs)", "Grade", "Connection", "Torque"]
                row1 = ["1", "SHOE", "2.00", "6.000", "4.892", "", "", "BUTT", ""]
                row2 = ["21", "JOINT", "933.22", "5.500", "4.892", "17.0", "K-55", "BUTT", ""]
                for y, row in ((305, headers), (318, row1), (330, row2)):
                    for x, val in zip(edges, row):
                        if val:
                            up.insert_text((x + 2, y), val, fontsize=7.0)
                up.set_rotation(270)
                p2 = pdf.new_page(width=612, height=792)
                p2.insert_text((50, 100), "Follow prose.", fontsize=10)
                pdf.save(pdf_path)

            layer = source_page(pdf_path, 1, upright=True)
            self.assertEqual(layer["rotation"], 270)
            self.assertTrue(layer["upright_for_pairing"])
            matches = list(read_page(layer, allow_rotated=True))
            self.assertEqual(len(matches), 1)
            _, table_res = matches[0]
            self.assertIsNotNone(table_res)
            self.assertEqual(table_res["grid"][0][3], "O.D.(ins)")
            self.assertEqual(table_res["grid"][2][2:7], ["933.22", "5.500", "4.892", "17.0", "K-55"])
            # Physical bbox must lie inside 792x612 displayed frame of /Rotate 270
            bx = table_res["bbox"]
            self.assertTrue(0 <= bx[0] < bx[2] <= 792 and 0 <= bx[1] < bx[3] <= 612, bx)

            # Verify repair_document preserves existing table & section IDs and emits no native_trimmed_rows in K1 parts
            existing_tbl = {"table_id": "doc#t0001", "source_ref": "#/tables/0", "header_rows": 1, "num_rows": 2,
                            "num_cols": 2, "grid": [["A", "B"], ["1", "2"]], "rows_text": ["A: 1; B: 2"],
                            "cells": [{"r": 0, "c": 0, "row_span": 1, "col_span": 1, "text": "A", "is_header": True},
                                      {"r": 0, "c": 1, "row_span": 1, "col_span": 1, "text": "B", "is_header": True},
                                      {"r": 1, "c": 0, "row_span": 1, "col_span": 1, "text": "1", "is_header": False},
                                      {"r": 1, "c": 1, "row_span": 1, "col_span": 1, "text": "2", "is_header": False}],
                            "regions": [{"page": 1, "bbox": [50, 100, 540, 360]}]}
            c_text1 = corpus_chunk("Lead prose.", page=1, section="Casing", section_path=["Casing"], ocr=False, quality="ok")
            c_tbl = corpus_chunk("| A | B |\n|---|---|\n| 1 | 2 |", page=1, type="table", table_id="doc#t0001",
                                 row_start=1, row_end=2, section="Casing", section_path=["Casing"], ocr=False, quality="ok")
            c_text2 = corpus_chunk("Follow prose.", page=2, pages=[2], section="Casing", section_path=["Casing"], ocr=False, quality="ok")
            out_chunks, out_tables, findings = repair_document(
                pdf_path, [{"page": 1, "mode": "text", "rotation": 270}, {"page": 2, "mode": "text", "rotation": 0}],
                [c_text1, c_tbl, c_text2], [existing_tbl], "doc", FID, 1500,
            )
            self.assertEqual(len(out_tables), 2)
            self.assertEqual(findings[0]["action"], "added")
            k1_tabs = logical_tables(out_tables, None, FID, "doc")
            self.assertEqual([t["table_id"] for t in k1_tabs], [f"{FID}:t1", f"{FID}:t2"])
            children, _ = map_children(FID, "doc", "eowr", out_chunks, k1_tabs, [], {})
            self.assertEqual([c["chunk_id"] for c in children if c["type"] == "text"],
                             [f"{FID}:s1:c0", f"{FID}:s1:c1"])

            # Also check trim_compound keeps K1 part schema free of native_trimmed_rows
            source = [["Size", "Grade"], ['7"', "J55"], ["Pump", "24"]]
            tcells = [TableCell(text=txt, start_row_offset_idx=r, end_row_offset_idx=r + 1,
                                start_col_offset_idx=c, end_col_offset_idx=c + 1, column_header=r == 0,
                                bbox=BoundingBox(l=30 + 60 * c, t=103 + 16 * r, r=70 + 60 * c, b=115 + 16 * r,
                                                 coord_origin=CoordOrigin.TOPLEFT))
                      for r, row in enumerate(source) for c, txt in enumerate(row)]
            ddoc = DoclingDocument(name="r")
            item = ddoc.add_table(data=TableData(num_rows=3, num_cols=2, table_cells=tcells),
                                  prov=ProvenanceItem(page_no=1, bbox=BoundingBox(l=20, t=99, r=240, b=152,
                                                                                  coord_origin=CoordOrigin.TOPLEFT),
                                                      charspan=(0, 0)))
            residual = trim_compound({"table_id": "doc#t0009", "source_ref": item.self_ref, "num_cols": 2,
                                      "regions": [{"page": 1, "bbox": [20, 99, 240, 152]}]},
                                     item, [20, 100, 240, 131], printed_tokens(["Size", "Grade", '7"', "J55"]), 800, [])
            built_trimmed = logical_tables([residual], ddoc, FID, "doc")[0]
            self.assertNotIn("native_trimmed_rows", built_trimmed["parts"][0])


if __name__ == "__main__":
    unittest.main()
