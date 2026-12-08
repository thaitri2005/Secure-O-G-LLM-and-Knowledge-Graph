"""Opt-in table reconstruction and source-grid review signals."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pymupdf

from graph_builder.corpus import activity_detail, financial_grids, provenance_caveats
from graph_builder.corpus.k1_config import load_k1_config
from graph_builder.corpus.text_layer import source_page

ROOT = Path(__file__).resolve().parents[1]
OPTIONS = {"financial_summary_recovery", "upright_activity_recovery"}


class DemoV3Tests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))

    def financial_source(self, title="Project Budget Summary"):
        path = self.directory / "financial.pdf"
        with pymupdf.open() as pdf:
            page = pdf.new_page(width=600, height=800)
            page.insert_text((210, 90), title, fontsize=11)
            edges = [40, 110, 225, 325, 425, 540]
            for y in (95, 118, 143, 164):
                page.draw_line((edges[0], y), (edges[-1], y), width=.4)
            for x in edges:
                page.draw_line((x, 118), (x, 143), width=.4)
            rows = (["ID", "Description", "Budget", "Actual", "% Spent"],
                    ["P17", "", "4,700", "1,000", "21.28 %"],
                    ["", "Totals $:", "4,700", "1,000", "21.28 %"])
            for y, row in zip((110, 138, 159), rows):
                for x, text in zip(edges, row):
                    page.insert_text((x + 4, y), text, fontsize=9)
            pdf.save(path)
        return path

    def test_default_configuration_keeps_recovery_off(self):
        default = load_k1_config()
        stored = json.loads((ROOT / "configs/corpus/k1.json").read_bytes())
        self.assertEqual(default, stored)
        self.assertTrue(OPTIONS.isdisjoint(default))
        candidate = load_k1_config(ROOT / "configs/corpus/candidates/k1_demo_v3.json")
        self.assertEqual({key: candidate[key] for key in OPTIONS}, dict.fromkeys(OPTIONS, True))
        self.assertEqual({key: value for key, value in candidate.items() if key not in OPTIONS}, default)

    def test_financial_columns_use_body_rules_and_merge_total_label(self):
        pdf = self.financial_source()
        [panel] = financial_grids.financial_panels(source_page(pdf, 1, upright=True))
        self.assertEqual(panel["grid"], [["ID", "Description", "Budget", "Actual", "% Spent"],
                                         ["P17", "", "4,700", "1,000", "21.28 %"],
                                         ["Totals $:", "", "4,700", "1,000", "21.28 %"]])
        unrelated = self.financial_source("Equipment Utilization")
        self.assertEqual(financial_grids.financial_panels(source_page(unrelated, 1, upright=True)), [])

    def test_unclaimed_panel_surfaces_against_a_nearby_chunk(self):
        from test_provenance_caveats import FID, RULES, chunk, part, release, table

        pdf = self.financial_source()
        candidates = provenance_caveats.source_grids_on_page(source_page(pdf, 1, upright=True), 1)
        [panel] = candidates
        signals = {(FID, 1): {"grid_candidates": candidates, "upright_turn": 0}}
        around = chunk("text", regions=[{"page": 1, "bbox": [30, 90, 550, 170]}])
        rows = provenance_caveats.caveats_for_release(release(chunks=[around]), RULES, signals)
        [finding] = [c for row in rows for c in row["caveats"] if c["tag"] == "unclaimed_source_grid"]
        self.assertEqual(finding["evidence"]["rows"], 2)
        claimed = dict(table("t1", [part(1, bbox=panel["bbox"])]), num_rows=3, num_cols=5)
        rows = provenance_caveats.caveats_for_release(release(chunks=[around], tables=[claimed]), RULES, signals)
        self.assertFalse(any(c["tag"] == "unclaimed_source_grid" for row in rows for c in row["caveats"]))

    def test_rotated_continuation_recovers_the_join_without_dropping_source_words(self):
        raw = ROOT / "data/raw/gdr1153_68-32_eowr.pdf"
        if not raw.is_file():
            self.skipTest("optional local end-of-well source is absent")
        panels, layers = activity_detail.upright_group(raw, {30: {}, 31: {}, 32: {}}, {}, 30)
        self.assertEqual([len(panel.rows) for panel in panels], [29, 25, 1])
        self.assertTrue(all(layer["upright_turn"] for layer in layers))
        self.assertTrue(activity_detail.continuation_row(panels[-1].rows[0]))
        source = Counter(token for panel in panels for row in panel.rows for cell in row for token in cell.split())
        table, _ = activity_detail.assemble(panels, "fixture", "fixture:activity", {"page": 30}, 1500)
        reconstructed = Counter(token for row in table["grid"][1:] for cell in row for token in cell.split())
        self.assertEqual(reconstructed, source)
