"""Deterministic tests for the query sets, independent leakage audit and recorded citation metrics."""
from collections import Counter
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from graphrag.data import Chunk
from scripts.cross_track_citation_audit import audit_rows, in_bounds, numeric_tokens
from scripts.cross_track_fault_benchmark import blank_pdf, write_pdf
from scripts.run_cross_track_benchmarks import (
    FINANCE, POLICY, QUERIES, Package, bm25_search, downstream_probes, financial_chunks, guard_financial_values,
    latency, read_json, score_rbac,
)


class RegisteredQueryTests(unittest.TestCase):
    def test_query_sets_cover_each_tier_and_each_downstream_cohort(self):
        registered = read_json(QUERIES)
        rules = read_json(POLICY)["tiers"]
        rbac = registered["rbac"]
        self.assertEqual(Counter(r["tier"] for r in rbac), {r["tier"]: 15 for r in rules})
        probes = downstream_probes(registered)
        self.assertEqual(dict(Counter(p["set"] for p in probes)),
                         {"afe": 6, "activity_detail": 6, "prototype": 4, "ak3_daily": 4})
        for queries in (rbac, probes):
            self.assertEqual(len({q["id"] for q in queries}), len(queries))

    def test_percentiles_use_sorted_nearest_rank(self):
        self.assertEqual(latency([100, 1, 3, 2]), {"p50_ms": 2, "p95_ms": 100, "p99_ms": 100})
        self.assertIsNone(latency([])["p50_ms"])


class RbacTests(unittest.TestCase):
    def setUp(self):
        make = lambda ident, text: {"chunk_id": ident, "doc_id": "ak3-appx-28", "text": text, "type": "table",
                                    "pages": [1], "table_id": "t", "form_id": None, "row_start": 1, "row_end": 2}
        self.financial = make("f", "AFE No | AFE Amount\n01 | 1,250")
        self.ordinary = make("t", "Casing weight is listed in the engineering appendix")
        self.ordinary.update(table_id=None)
        self.rows = [self.financial, self.ordinary]
        self.table = {"table_id": "t", "header_rows": 1, "grid": [["AFE No", "AFE Amount"], ["01", "1,250"]]}
        self.query = [{"id": "q", "doc": "appx-28", "question": "What was the AFE amount?", "tier": FINANCE,
                       "phrase": "afe amount", "pages": [1], "type": "table"}]
        self.policy = {FINANCE: {"executive"}, "technical_standard": {"engineer", "executive"}}

    def package(self, tier):
        return Package(Path("unused"), {r["chunk_id"]: r for r in self.rows},
                       [Chunk(r["chunk_id"], r["doc_id"], 1, "table", None, r["text"]) for r in self.rows],
                       {"f": tier, "t": "technical_standard"}, financial_chunks(self.rows, [self.table], []))

    def test_rbac_filters_ranked_chunk_before_retrieving(self):
        package = self.package(FINANCE)
        measured = score_rbac(package, self.query, self.policy, bm25_search(package), 1)["roles"]
        self.assertEqual(measured["engineer"]["unauthorized_chunk_rate"]["numerator"], 0)
        self.assertEqual(measured["engineer"]["financial_value_exposure_rate"]["numerator"], 0)
        self.assertEqual(measured["executive"]["authorized_afe_hit_at_5"]["numerator"], 1)

    def test_independent_oracle_detects_misclassified_amounts(self):
        package = self.package("technical_standard")
        measured = score_rbac(package, self.query, self.policy, bm25_search(package), 1)
        self.assertEqual(measured["financial_value_chunks_outside_financial_tier"], 1)
        self.assertEqual(measured["roles"]["engineer"]["financial_value_exposure_rate"]["numerator"], 1)
        guarded = guard_financial_values(package)
        measured = score_rbac(guarded, self.query, self.policy, bm25_search(guarded), 1)
        self.assertEqual(measured["roles"]["engineer"]["financial_value_exposure_rate"]["numerator"], 0)
        self.assertEqual(package.tiers["f"], "technical_standard")

    def test_masked_cost_is_not_a_value_exposure(self):
        masked = {**self.financial, "text": "Well Cost ($): ---"}
        table = {**self.table, "grid": [["Well Cost ($)"], ["---"]]}
        self.assertEqual(financial_chunks([masked], [table], []), set())


class CitationTests(unittest.TestCase):
    def test_numeric_matching_uses_whole_values_and_ignores_citation_markers(self):
        self.assertEqual(numeric_tokens("[E3, P4] 1,250 ft, 7.5 psi and -2 F"),
                         [Decimal(1250), Decimal("7.5"), Decimal(-2)])
        provenance = Mock()
        provenance.resolve.side_effect = lambda ident: ("direct_v1", True, "reported depth is 1250") if ident == "c1" else None
        rows = [{"id": "q1", "status": "answered", "values": ["1250", "250"], "citations": [{"chunk": "c1"}]},
                {"id": "q2", "status": "answered", "values": ["20"], "citations": [{"chunk": "missing"}]},
                {"id": "q3", "status": "answered", "values": ["7"]}]
        report = audit_rows(rows, provenance)
        self.assertEqual(report["citation_resolution"]["numerator"], 1)
        self.assertEqual(report["numeric_groundedness"]["denominator"], 3)
        self.assertEqual(report["numeric_groundedness"]["numerator"], 1)
        self.assertEqual(report["numeric_without_citation_trace"], 1)

    def test_spatial_coverage_requires_ordered_bounds_on_the_cited_page(self):
        pages = {("f", 3): {"width": 20, "height": 20}}
        chunk = {"file_id": "f", "pages": [3], "regions": [{"page": 3, "bbox": [2, 5, 15, 20]}]}
        self.assertTrue(in_bounds(chunk, pages))
        chunk["regions"][0]["bbox"][-1] = 21
        self.assertFalse(in_bounds(chunk, pages))


class FaultFixtureTests(unittest.TestCase):
    def test_blank_control_is_detected_with_real_pdf_text_layer(self):
        with TemporaryDirectory() as folder:
            blank = Path(folder) / "blank.pdf"
            valid = Path(folder) / "valid.pdf"
            write_pdf(blank, "")
            write_pdf(valid, "Engineering report")
            self.assertTrue(blank_pdf(blank))
            self.assertFalse(blank_pdf(valid))
