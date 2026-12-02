"""RBAC sensitivity labels (WS3, design 4.6 tests (1)-(19), addendum R3-1 tests (20)-(23), leak checks R3-14)."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import unittest

from graph_builder.corpus import access_control
from graph_builder.corpus.sidecars import dumps_row

ROOT = Path(__file__).resolve().parents[1]
RULES = access_control.load_rules(access_control.DEFAULT_RULES)
TOP = "confidential_financial"
FID = "f" + "1" * 16
# Hash-valued fields (R3-14) and record identifiers (hex ids can contain any digit run) are not printed values.
HASH_KEYS = re.compile(r"^(rules_sha256|release_identity|sha256.*|record_id|file_id|chunk_id|table_id|form_id|parent_id"
                       r"|inherited_from)$")


def file_row(fid=FID, document_type="eowr", doc_id="synthetic_doc", original_name="synthetic.pdf"):
    return {"doc_id": doc_id, "document_type": document_type, "file_id": fid, "license": {"id": "CC-BY-4.0", "url": ""},
            "original_name": original_name, "page_count": 3, "sha256": "0" * 64, "text": f"text/{fid}.txt"}


def page_row(page, fid=FID):
    return {"file_id": fid, "page": page, "page_id": f"{fid}:p{page}", "mode": "text", "status": "ok"}


def table_row(number, grid, header_rows=1, page=1, fid=FID):
    tid = f"{fid}:t{number}"
    cells = [{"r": r, "c": c, "text": text, "is_header": r < header_rows, "row_span": 1, "col_span": 1}
             for r, row in enumerate(grid) for c, text in enumerate(row)]
    return {"table_id": tid, "file_id": fid, "doc_id": "synthetic_doc", "grid": grid, "cells": cells,
            "header_rows": header_rows, "num_rows": len(grid), "num_cols": max(map(len, grid)), "pages": [page],
            "regions": [{"bbox": [0, 0, 10, 10], "page": page}],
            "parts": [{"page": page, "row_start": 0, "row_end": len(grid), "bbox": [0, 0, 10, 10], "header": [],
                       "source_ref": "#/tables/0"}]}


def form_row(number, fields, reference_text="", page=1, fid=FID):
    return {"form_id": f"{fid}:f{number}", "file_id": fid, "doc_id": "synthetic_doc", "page": page,
            "fields": [{"key": key, "value": value} for key, value in fields], "reference_text": reference_text}


def chunk_row(cid, text, page=1, table_id=None, form_id=None, parent_id=None, fid=FID):
    return {"chunk_id": f"{fid}:{cid}", "file_id": fid, "doc_id": "synthetic_doc", "text": text, "page": page,
            "pages": [page], "regions": [{"bbox": [0, 0, 1, 1], "page": page}], "table_id": table_id,
            "form_id": form_id, "parent_id": parent_id or f"{fid}:{cid.split(':')[0]}",
            "type": "table" if table_id else "form" if form_id else "text"}


def release(tables=(), forms=(), chunks=(), document_type="eowr", pages=(1, 2, 3), **file_keys):
    parents = sorted({c["parent_id"] for c in chunks})
    return {"manifest": {"identity": "synthetic-identity"}, "files": [file_row(document_type=document_type, **file_keys)],
            "pages": [page_row(p) for p in pages],
            "parents": [{"parent_id": p, "file_id": FID, "pages": [1], "type": "section"} for p in parents],
            "tables": list(tables), "forms": list(forms), "chunks": list(chunks)}


def rows_by(rows, record_type):
    return [r for r in rows if r["record_type"] == record_type]


def one(rows, record_type, record_id=None):
    found = [r for r in rows_by(rows, record_type) if record_id is None or r["record_id"] == record_id]
    assert len(found) == 1, (record_type, record_id, len(found))
    return found[0]


def strings(value, key=None):
    """Every string value of parsed rows, with hash-valued fields removed (R3-14)."""
    if key is not None and HASH_KEYS.match(key):
        return
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from strings(v, k)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


def rule_ids(entries):
    return sorted(e["rule_id"] for e in entries)


class FieldAndTextTests(unittest.TestCase):
    def test_01_daily_cost_field_with_value_is_confidential(self):
        rows = access_control.classify_release(release(forms=[form_row(1, [("Daily Cost / Mud ($):", "675,276 / 0")])]), RULES)
        form = one(rows, "form")
        self.assertEqual(form["sensitivity"], TOP)
        self.assertEqual(form["decision"], "signal")
        self.assertIn("fin_cost_label", rule_ids(form["signals"]))
        self.assertEqual(form["allowed_roles"], ["executive", "finance_controller", "operations_manager"])

    def test_02_masked_daily_cost_stays_at_baseline(self):
        for document_type, baseline in (("eowr", "technical_standard"), ("daily_report", "operational_internal")):
            rows = access_control.classify_release(
                release(forms=[form_row(1, [("Daily Cost / Mud ($):", "---")])], document_type=document_type), RULES)
            form = one(rows, "form")
            self.assertEqual(form["sensitivity"], baseline)
            self.assertEqual(form["decision"], "baseline")
            self.assertEqual(form["signals"], [])
            self.assertTrue(form["masked_signals"])
            self.assertTrue(all(m["value_shape"] == "masked" and m["mask"] == "---" for m in form["masked_signals"]))

    def test_03_actual_currency_label(self):
        signals, masked = access_control.scan_field("Actual ($)", "1,714,090", RULES)
        self.assertEqual(rule_ids(signals), ["fin_currency_label"])
        self.assertEqual(signals[0]["label"], "Actual ($)")
        self.assertEqual(masked, [])

    def test_04_afe_reference(self):
        signals, _ = access_control.scan_field("AFE No.", "01", RULES)
        self.assertEqual(rule_ids(signals), ["fin_afe_reference"])
        signals, masked = access_control.scan_field("AFE No.", "---", RULES)
        self.assertEqual(signals, [])
        self.assertEqual(rule_ids(masked), ["fin_afe_reference"])

    def test_05_cost_column_masked_or_valued(self):
        masked_table = table_row(1, [["Item Description", "Qty.", "Cost"], ["Barite", "10", "---"], ["Gel", "4", "---"]])
        rows = access_control.classify_release(release(tables=[masked_table]), RULES)
        table = one(rows, "table")
        self.assertEqual(table["sensitivity"], "technical_standard")
        column = [m for m in table["masked_signals"] if m["rule_id"] == "fin_table_column"]
        self.assertEqual(len(column), 1)
        self.assertEqual(column[0]["counts"], {"values": 0, "masked": 2, "non_matching": 0})
        valued = table_row(1, [["Item Description", "Qty.", "Cost"], ["Barite", "10", "---"], ["Gel", "4", "1,250.00"]])
        table = one(access_control.classify_release(release(tables=[valued]), RULES), "table")
        self.assertEqual(table["sensitivity"], TOP)
        self.assertIn("fin_table_column", rule_ids(table["signals"]))

    def test_06_merged_rimbase_cell_gives_masks_only(self):
        text = ("Report For 01-Mar-19 GRG Well Name: 68-32 State: UT Wellbore 0.00 09-Mar-19 Daily Cost / Mud ($): --- "
                "AFE No. AFE ($) Actual ($) --- --- ---")
        signals, masked = access_control.scan_text(text, RULES)
        self.assertEqual(signals, [])
        self.assertEqual(rule_ids(masked), ["fin_cost_label", "fin_currency_label"])
        self.assertEqual({m["label"] for m in masked}, {"Daily Cost / Mud ($)", "($)"})

    def test_07_ambiguous_header_gives_no_signal(self):
        table = table_row(1, [["Depth", "($): Well Cost Next BOP"], ["1200", "59.72"]])
        signals, masked = access_control.scan_table(table, RULES)
        self.assertEqual(signals, [])
        self.assertEqual([m["reason"] for m in masked], ["ambiguous_header"])
        self.assertEqual(one(access_control.classify_release(release(tables=[table]), RULES), "table")["sensitivity"],
                         "technical_standard")

    def test_08_dollar_cell_is_confidential(self):
        table = table_row(1, [["Totals", "Well"], ["$: 1,714,090", "x"]])
        row = one(access_control.classify_release(release(tables=[table]), RULES), "table")
        self.assertEqual(row["sensitivity"], TOP)
        self.assertEqual(rule_ids(row["signals"]), ["fin_currency_label"])
        self.assertEqual(row["signals"][0]["where"], "cell")
        self.assertEqual(row["signals"][0]["location"]["row"], 1)

    def test_09_text_daily_cost_line(self):
        chunk = chunk_row("s1:c0", "Operations summary\nDaily Cost: 675,276\nNext activity")
        row = one(access_control.classify_release(release(chunks=[chunk]), RULES), "chunk")
        self.assertEqual(row["sensitivity"], TOP)
        self.assertEqual(row["signals"][0]["location"]["line"], 1)
        self.assertEqual(row["signals"][0]["label"], "Daily Cost")

    def test_10_currency_amounts(self):
        for text in (">$100K", "~$20K", "Estimated Savings or Cost Avoidance: >$100K", "US$ 1,250.00", "VND 1.714.090",
                     "$1714090"):
            signals, _ = access_control.scan_text(text, RULES)
            self.assertIn("fin_currency_amount", rule_ids(signals), text)
        for text in ("$", "Cost $", "price in $ terms"):
            self.assertEqual(access_control.scan_text(text, RULES)[0], [], text)

    def test_11_negatives_do_not_escalate(self):
        texts = ["low-cost bit design reduced trips", "cost of the cement plug was discussed",
                 "AFE was approved before spud and the AFE scope covers casing", "Cost $\n0",
                 "Bit cost per foot was reviewed: see the table below", "Mud weight: 9.2 ppg; total cost was not reported"]
        for text in texts:
            signals, _ = access_control.scan_text(text, RULES)
            self.assertEqual(signals, [], text)
        for header in ("Costume Code", "Mud Volume Amount (bbl)"):
            table = table_row(1, [["Item", header], ["a", "1,250"], ["b", "300"]])
            row = one(access_control.classify_release(release(tables=[table]), RULES), "table")
            self.assertEqual(row["sensitivity"], "technical_standard", header)
            self.assertEqual(row["signals"], [], header)
        chunk = chunk_row("s1:c0", "The low-cost bit design reduced trips; cost of the cement plug was discussed.")
        self.assertEqual(one(access_control.classify_release(release(chunks=[chunk]), RULES), "chunk")["decision"],
                         "baseline")

    def test_12_vietnamese_cost_label(self):
        signals, _ = access_control.scan_text("Chi phí ngày: 1.714.090", RULES)
        self.assertEqual(rule_ids(signals), ["fin_cost_label"])
        signals, _ = access_control.scan_field("Ngân sách:", "2.500.000", RULES)
        self.assertEqual(rule_ids(signals), ["fin_cost_label"])


class PropagationTests(unittest.TestCase):
    def test_13_inheritance_both_ways_parent_page_and_file(self):
        quiet = table_row(1, [["Item", "Qty"], ["Barite", "10"]], page=1)
        loud = table_row(2, [["Item", "Daily Cost"], ["Barite", "1,250"]], page=2)
        chunks = [chunk_row("t1:c0", "| Item | Qty |\n| Barite | 10 |\nDaily Cost: 12", page=1, table_id=quiet["table_id"]),
                  chunk_row("t2:c0", "| Item | Total |", page=2, table_id=loud["table_id"]),
                  chunk_row("s3:c0", "Drilled ahead to 1200 ft.", page=3)]
        rows = access_control.classify_release(release(tables=[quiet, loud], chunks=chunks), RULES)
        t1 = one(rows, "table", quiet["table_id"])
        self.assertEqual((t1["sensitivity"], t1["decision"], t1["inherited_from"]), (TOP, "inherited", [f"{FID}:t1:c0"]))
        c2 = one(rows, "chunk", f"{FID}:t2:c0")
        self.assertEqual((c2["sensitivity"], c2["decision"], c2["inherited_from"]), (TOP, "inherited", [loud["table_id"]]))
        self.assertEqual(one(rows, "chunk", f"{FID}:s3:c0")["sensitivity"], "technical_standard")
        self.assertEqual(one(rows, "parent", f"{FID}:t1")["sensitivity"], TOP)
        self.assertEqual(one(rows, "parent", f"{FID}:s3")["sensitivity"], "technical_standard")
        pages = {r["page"]: r for r in rows_by(rows, "page")}
        self.assertEqual((pages[1]["sensitivity"], pages[2]["sensitivity"], pages[3]["sensitivity"]),
                         (TOP, TOP, "technical_standard"))
        self.assertEqual(pages[1]["decision"], "inherited")
        file = one(rows, "file")
        self.assertEqual(file["sensitivity"], "technical_standard")
        self.assertEqual(file["sensitivity_baseline"], "technical_standard")
        self.assertEqual(file["sensitivity_max"], TOP)
        self.assertEqual(file["allowed_roles"], sorted(RULES.roles["technical_standard"]))
        self.assertEqual(file["whole_document_roles"], sorted(RULES.roles[TOP]))
        self.assertEqual(file["contains_tiers"], ["technical_standard", TOP])
        self.assertEqual(file["restricted_record_count"], 6)  # 2 tables, 2 table chunks, 2 parents

    def test_row_order_and_keys(self):
        rows = access_control.classify_release(
            release(tables=[table_row(1, [["a"], ["b"]])], forms=[form_row(1, [("Well ID:", "X-1")])],
                    chunks=[chunk_row("s1:c0", "text")]), RULES)
        self.assertEqual([r["record_type"] for r in rows], ["file", "page", "page", "page", "parent", "table", "form", "chunk"])
        self.assertEqual(len({tuple(sorted(r)) for r in rows}), 1)

    def test_rows_validate_against_the_sidecar_schema(self):
        import jsonschema

        schema = json.loads((ROOT / "configs/corpus/sidecar_schemas/security_metadata.schema.json").read_text(encoding="utf-8"))
        validator = jsonschema.Draft202012Validator(schema)
        rows = access_control.classify_release(release(
            tables=[table_row(1, [["Depth", "($): Well Cost Next BOP", "Cost"], ["1", "2", "---"]])],
            forms=[form_row(1, [("Daily Cost / Mud ($):", "675,276 / 0"), ("AFE No.", "---")], "Totals $: 1,250")],
            chunks=[chunk_row("s1:c0", "Daily Cost: 12\n>$100K")]), RULES)
        for row in rows:
            self.assertEqual(list(validator.iter_errors(row)), [], row["record_type"])

    def test_15_determinism_and_rules_key_order(self):
        data = release(forms=[form_row(1, [("Daily Cost / Mud ($):", "675,276 / 0")])],
                       chunks=[chunk_row("s1:c0", "Daily Cost: 12")])
        first = "".join(map(dumps_row, access_control.classify_release(copy.deepcopy(data), RULES)))
        second = "".join(map(dumps_row, access_control.classify_release(copy.deepcopy(data), RULES)))
        self.assertEqual(first, second)
        raw = json.loads(access_control.DEFAULT_RULES.read_text(encoding="utf-8"))
        reordered = access_control.load_rules(dict(reversed(list(raw.items()))))
        self.assertEqual(reordered.sha256, RULES.sha256)
        self.assertEqual("".join(map(dumps_row, access_control.classify_release(copy.deepcopy(data), reordered))), first)

    def test_16_rules_validation_errors(self):
        raw = json.loads(access_control.DEFAULT_RULES.read_text(encoding="utf-8"))
        cases = {
            "unknown top key": lambda r: r.update(extra=1),
            "bad regex": lambda r: r["signals"][0].update(label="(unclosed"),
            "bad tier": lambda r: r["signals"][0].update(tier="secret"),
            "missing default": lambda r: r["document_type_baseline"].pop("default"),
            "baseline not a tier": lambda r: r["document_type_baseline"].update(eowr="public"),
            "duplicate rank": lambda r: r["tiers"][1].update(rank=0),
            "bad role": lambda r: r["tiers"][0].update(allowed_roles=["Drilling Engineer"]),
            "empty roles": lambda r: r["tiers"][0].update(allowed_roles=[]),
            "missing tier": lambda r: r["tiers"].pop(),
            "unknown rule key": lambda r: r["signals"][0].update(extra="x"),
            "unknown kind": lambda r: r["signals"][0].update(kind="magic"),
            "duplicate rule id": lambda r: r["signals"][1].update(rule_id=r["signals"][0]["rule_id"]),
            "bad min_values": lambda r: next(s for s in r["signals"] if s["kind"] == "table_column").update(min_values=0),
            "value_token without group": lambda r: r.update(value_token="^\\S+"),
            "wrong schema_version": lambda r: r.update(schema_version="access-rules/2"),
        }
        for name, mutate in cases.items():
            broken = copy.deepcopy(raw)
            mutate(broken)
            with self.assertRaises(ValueError, msg=name):
                access_control.load_rules(broken)

    def test_17_doc_id_and_original_name_do_not_matter(self):
        forms = [form_row(1, [("Daily Cost / Mud ($):", "675,276 / 0")])]
        chunks = [chunk_row("s1:c0", "Daily Cost: 12")]
        first = access_control.classify_release(release(forms=forms, chunks=chunks), RULES)
        renamed = access_control.classify_release(release(forms=forms, chunks=chunks, doc_id="dailyreport_nocost_cost",
                                                          original_name="appx_28_dailyreportdetailrpt.pdf"), RULES)
        self.assertEqual(first, renamed)


class ReferenceTextAndLeakTests(unittest.TestCase):
    def test_14_evidence_never_holds_the_value(self):
        data = release(forms=[form_row(1, [("Daily Cost / Mud ($):", "675,276 / 0"), ("Actual ($)", "1,714,090")])],
                       tables=[table_row(1, [["Totals", "x"], ["$: 1,714,090", "y"]])],
                       chunks=[chunk_row("s1:c0", "Daily Cost: 675,276")])
        rows = access_control.classify_release(data, RULES)
        self.assertTrue(any(r["sensitivity"] == TOP for r in rows))
        payload = "".join(map(dumps_row, rows))
        for value in ("675,276", "1,714,090"):
            self.assertNotIn(value.encode(), payload.encode("utf-8"))
        texts = [s for row in rows for s in strings(row)]
        for value in ("675,276", "675276", "1,714,090", "1714090"):
            self.assertFalse(any(value in s for s in texts), value)

    def test_18_reference_text_line_escalates_a_weather_form(self):
        reference = "Sky Condition: Clear\nVisibility: 10\nTotal Daily Rental Cost $: 48,213\nComments: none"
        form = form_row(1, [("Sky Condition:", "Clear"), ("Visibility:", "10"), ("Comments:", "none")], reference, page=2)
        rows = access_control.classify_release(release(forms=[form]), RULES)
        row = one(rows, "form")
        self.assertEqual(row["sensitivity"], TOP)
        signal = next(s for s in row["signals"] if s["where"] == "reference_text")
        self.assertEqual(signal["location"]["line"], 2)
        self.assertEqual(signal["rule_id"], "fin_currency_label")
        self.assertTrue(row["reference_text_restricted"])
        self.assertEqual(row["restricted_field_indices"], [])
        self.assertEqual(next(r for r in rows_by(rows, "page") if r["page"] == 2)["sensitivity"], TOP)
        texts = [s for r in rows for s in strings(r)]
        self.assertFalse(any("48,213" in s or "48213" in s for s in texts))
        self.assertNotIn(b"48,213", "".join(map(dumps_row, rows)).encode("utf-8"))
        masked_form = form_row(1, [("Sky Condition:", "Clear")], reference.replace("48,213", "---"), page=2)
        row = one(access_control.classify_release(release(forms=[masked_form]), RULES), "form")
        self.assertEqual(row["sensitivity"], "technical_standard")
        self.assertFalse(row["reference_text_restricted"])
        self.assertTrue(any(m["where"] == "reference_text" for m in row["masked_signals"]))

    def test_19_restricted_field_indices(self):
        form = form_row(1, [("Well ID:", "X-1"), ("Daily Cost / Mud ($):", "675,276 / 0")])
        row = one(access_control.classify_release(release(forms=[form]), RULES), "form")
        self.assertEqual(row["restricted_field_indices"], [1])
        self.assertEqual(row["sensitivity"], TOP)


class AnchoredLabelTests(unittest.TestCase):
    """Addendum R3-1: segments never cross ``|``; label rules are anchored at the colon."""

    def test_20_tel_no_inside_markdown_cells(self):
        signals, _ = access_control.scan_text("| AFE No. AFE ($) Actual ($) --- | Tel No.: 7 |", RULES)
        self.assertEqual(signals, [])

    def test_21_label_is_the_rule_match_not_the_segment(self):
        signals, _ = access_control.scan_text("AFE Amount 1,714,090 Daily Cost: 12", RULES)
        self.assertEqual(rule_ids(signals), ["fin_cost_label"])
        self.assertEqual(signals[0]["label"], "Daily Cost")
        rows = access_control.classify_release(release(chunks=[chunk_row("s1:c0", "AFE Amount 1,714,090 Daily Cost: 12")]), RULES)
        texts = [s for r in rows for s in strings(r)]
        self.assertFalse(any("1,714,090" in s or "1714090" in s for s in texts))
        self.assertNotIn(b"1,714,090", "".join(map(dumps_row, rows)).encode("utf-8"))

    def test_22_printed_zero_is_a_value(self):
        signals, _ = access_control.scan_text("Cost ($): 0/0", RULES)
        self.assertIn("fin_cost_label", rule_ids(signals))
        for zero in ("0", "0.00"):
            self.assertTrue(access_control.scan_field("Well Cost ($):", zero, RULES)[0], zero)
        for mask in ("---", "n/a", "*", "--- / ---"):
            signals, masked = access_control.scan_field("Well Cost ($):", mask, RULES)
            self.assertEqual((signals, bool(masked)), ([], True), mask)

    def test_23_anchored_cost_label(self):
        rule = next(r for r in RULES.label_rules if r.rule_id == "fin_cost_label")
        for label in ("Daily Cost / Mud ($)", "Well Cost ($)", "Daily Cost", "Cost ($)"):
            self.assertIsNotNone(rule.label.search(label), label)
        self.assertIsNone(rule.label.search("Cost ($) Tel No."))

    def test_value_followed_by_another_label(self):
        signals, _ = access_control.scan_text("Daily Cost: 12 / Well Cost: 15", RULES)
        self.assertEqual([s["label"] for s in signals], ["Daily Cost", "Well Cost"])
        signals, _ = access_control.scan_text("Depth: 12 / Well Cost: 15", RULES)
        self.assertEqual([s["label"] for s in signals], ["Well Cost"])


def real_release() -> Path | None:
    """Addendum B-5 lookup order."""
    candidates = [os.environ.get("TRACK_A_K1_RELEASE"), ROOT / "data/interim/k1-baseline-f2d7097", ROOT / "data/interim/k1/demo-v2"]
    for candidate in candidates:
        if candidate and (Path(candidate) / "manifest.json").is_file():
            return Path(candidate)
    return None


def showcase_sha256() -> dict[str, str]:
    """sha256 of the AK-3 daily-report pair: from the WS1 gold ``sources`` when present, else from data/raw."""
    found = {}
    gold = ROOT / "configs/benchmarks/track_a_gold_v1.json"
    if gold.is_file():
        try:
            sources = json.loads(gold.read_text(encoding="utf-8")).get("sources") or {}
        except json.JSONDecodeError:
            sources = {}
        for key, source in (sources.items() if isinstance(sources, dict) else []):
            text = json.dumps([key, source]).lower()
            if "dailyreportdetailrpt" in text and isinstance(source, dict) and source.get("sha256"):
                found["nocost" if "nocost" in text else "cost"] = source["sha256"]
    for pdf in sorted((ROOT / "data/raw").glob("*dailyreportdetailrpt*.pdf")):
        found.setdefault("nocost" if "nocost" in pdf.name else "cost", hashlib.sha256(pdf.read_bytes()).hexdigest())
    return found


class RealReleaseTests(unittest.TestCase):
    """Design 4.4 showcase on a real release, identified by sha256 only; skipped with a reason when absent."""

    @classmethod
    def setUpClass(cls):
        cls.release = real_release()
        if cls.release is None:
            raise unittest.SkipTest("set TRACK_A_K1_RELEASE or keep data/interim/k1-baseline-f2d7097")
        files = [json.loads(line) for line in (cls.release / "files.jsonl").read_text(encoding="utf-8").splitlines() if line]
        by_sha = {f["sha256"]: f["file_id"] for f in files}
        pair = showcase_sha256()
        cls.ids = {name: by_sha.get(sha) for name, sha in pair.items()}
        if not cls.ids.get("nocost") or not cls.ids.get("cost"):
            raise unittest.SkipTest("AK-3 appx 27/28 not in the release (matched by sha256)")
        cls.rows = access_control.classify_release(cls.release, RULES)
        cls.data = access_control.release_data(cls.release)

    def file_rows(self, name):
        return [r for r in self.rows if r["file_id"] == self.ids[name]]

    def test_nocost_edition_has_no_confidential_record_and_masked_cost_labels(self):
        rows = self.file_rows("nocost")
        self.assertEqual([r["record_id"] for r in rows if r["sensitivity"] == TOP], [])
        labels = {m["label"] for r in rows if r["record_type"] == "form" for m in r["masked_signals"] if m["where"] == "field"}
        for label in ("AFE ($)", "AFE No.", "Actual ($)", "Daily Cost / Mud ($)", "Well Cost ($)"):
            self.assertIn(label, labels)

    def test_cost_edition_is_confidential_by_content(self):
        rows = self.file_rows("cost")
        for kind in ("form", "table", "chunk"):
            self.assertTrue(any(r["record_type"] == kind and r["sensitivity"] == TOP for r in rows), kind)
        tier = {(r["record_type"], r["record_id"]): r["sensitivity"] for r in rows}
        afe = [t for t in self.data["tables"] if t["file_id"] == self.ids["cost"]
               and any("AFE Amount" in (cell or "") for row in t["grid"][:t["header_rows"]] for cell in row)]
        self.assertTrue(afe)
        self.assertTrue(all(tier[("table", t["table_id"])] == TOP for t in afe))
        money = re.compile(r"\$[ \t]*:[ \t]*[-+]?\d")
        priced = [f for f in self.data["forms"] if f["file_id"] == self.ids["cost"]
                  and any(money.search(line) or RULES.currency_amount.search(line)
                          for line in (f.get("reference_text") or "").splitlines())]
        self.assertTrue(priced)
        self.assertTrue(all(tier[("form", f["form_id"])] == TOP for f in priced))

    def test_no_escalation_through_telephone_labels(self):
        self.assertFalse([r["record_id"] for r in self.rows for s in r["signals"]
                          if (s["label"] or "").lower().startswith("tel")])

    def test_restricted_values_are_not_in_the_rows(self):
        texts = set()
        for row in self.rows:
            texts.update(strings(row))
        forms = {f["form_id"]: f for f in self.data["forms"]}
        values = set()
        for row in self.rows:
            if row["record_type"] == "form":
                for index in row["restricted_field_indices"]:
                    value = str(forms[row["record_id"]]["fields"][index]["value"]).strip()
                    if len(value) >= 4 and re.search(r"\d", value):
                        values.add(value)
        self.assertTrue(values)
        joined = "\n".join(texts)
        self.assertEqual(sorted(v for v in values if v in joined), [])


if __name__ == "__main__":
    unittest.main()
