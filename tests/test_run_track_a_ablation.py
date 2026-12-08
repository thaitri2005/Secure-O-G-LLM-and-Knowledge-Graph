"""Verify registration boundaries and gold-score accounting."""
import unittest

from scripts import run_track_a_ablation as ablation


class AblationTests(unittest.TestCase):

    def test_config_derivation_is_cumulative_and_full_profile_is_exact(self):
        spec = ablation.read_json(ablation.SPEC)
        base = ablation.read_json(ablation.ROOT / spec["base_config"])
        stages = ablation.stage_configs(spec, base)
        assert list(stages) == ["C0_raw_docling", "C1_upright_casing", "C2_multipage_join",
                                "C3_domain_table_repairs", "C4_full_track_a"]
        raw, casing, joined, repaired, full = stages.values()
        assert raw["table_rules"] == {}
        assert all(value is False for key, value in raw.items() if key.startswith(("repair_", "recover_")))
        assert all(key not in raw for key in ("table_join", "form_blocks", "section_context", "document_context"))
        assert not raw["report_context"]["document_types"]
        assert raw["forms"]["generic"] is False
        assert casing == dict(raw, table_rules={"casing": base["table_rules"]["casing"]})
        assert joined == dict(casing, table_join=base["table_join"])
        assert repaired["table_rules"] == base["table_rules"]
        assert all(repaired[key] == value for key, value in base.items() if key.startswith(("repair_", "recover_")))
        assert repaired["forms"] == raw["forms"]
        assert full == base
        casing["table_rules"]["casing"].clear()
        assert full["table_rules"]["casing"] and joined["table_rules"]["casing"]


    def test_score_uses_counted_cases_and_micro_totals(self):
        first = {"status": "EVALUATED", "counted": True, "kind": "keyed_cells",
                 "metrics": {"exact": {"numerator": 2, "denominator": 3}}}
        second = dict(first, metrics={"exact": {"numerator": 1, "denominator": 1}})
        join = dict(first, kind="table_join", metrics={"correct": False})
        assert ablation.score_totals({"cases": [first, second, join, dict(first, counted=False),
                                               dict(first, status="NOT_IN_RELEASE", metrics={})]}) == {
            "keyed_cells": {"numerator": 3, "denominator": 4, "value": 0.75},
            "table_join": {"numerator": 0, "denominator": 1, "value": 0},
        }
