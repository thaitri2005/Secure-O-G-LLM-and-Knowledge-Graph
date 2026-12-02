"""WS4: content-based report classifier, the rimbase_ddr layout profile and the offline NDA guard (synthetic, no network)."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from graph_builder.corpus import offline_guard, template_profiles as tp
from graph_builder.corpus.catalog import Corpus
from graph_builder.corpus.config import fingerprint as make_fingerprint, load_config
from graph_builder.corpus.k1_config import load_k1_config, validate_k1_config
from graph_builder.corpus.k1_export import export_k1
from graph_builder.corpus.process import process_document
from graph_builder.corpus.store import read_jsonl
from test_chunking import add_text, make_document
from test_corpus_forms import TEMPLATE_LABELS, extract_from, form_layer, layer as forms_layer, word
from test_corpus_k1 import OCR
from test_corpus_section_context import text_pdf

ROOT = Path(__file__).resolve().parents[1]
PROFILES = tp.load_profiles()
K1 = load_k1_config(ROOT / "configs/corpus/k1.json")
PROFILE = PROFILES["profiles"]["rimbase_ddr"]
SPAN = PROFILE["report_span"]


def classify(lines, **kwargs):
    return tp.classify_header(lines, PROFILES, **kwargs)


def boxed_row(groups: list[tuple[float, str]], height: float = 10.0) -> dict:
    """A page_lines-like row: each (x, text) group is a run of words 2 pt apart; words are 6 pt per character."""
    words = []
    for x, text in groups:
        for token in text.split():
            words.append({"text": token, "bbox": [x, 100.0, x + 6 * len(token), 100.0 + height]})
            x += 6 * len(token) + 2
    return {"words": words, "top": 100.0, "bottom": 100.0 + height}


# ---------------------------------------------------------------------------------------------------- classifier


class ClassifierTests(unittest.TestCase):
    def test_english_titles_of_each_family(self):
        for line, family, dtype in (("Daily Drilling Report", "ddr", "daily_report"),
                                    ("End of Well Report", "eowr", "eowr"),
                                    ("Well Completion Report", "completion", "completion_report")):
            result = classify([line])
            self.assertEqual((result["status"], result["family"], result["document_type"], result["language"]),
                             ("SUPPORTED", family, dtype, "en"), line)
            self.assertIn(f"title:{family}:", " ".join(result["reasons"]))

    def test_vietnamese_with_and_without_diacritics(self):
        for line in ("BÁO CÁO KHOAN HẰNG NGÀY", "BAO CAO KHOAN HANG NGAY", "Báo cáo khoan hằng ngày"):
            result = classify([line])
            self.assertEqual((result["status"], result["family"], result["language"]), ("SUPPORTED", "ddr", "vi"), line)
        self.assertEqual(classify(["BÁO CÁO KẾT THÚC GIẾNG"])["family"], "eowr")
        self.assertEqual(classify(["Bao cao hoan thien gieng"])["family"], "completion")

    def test_support_keywords_raise_confidence_and_set_mixed_language(self):
        plain = classify(["Daily Drilling Report"])
        supported = classify(["Daily Drilling Report", "Report No: 4 Rig: Example 7", "Giếng: X-1"])
        self.assertGreater(supported["confidence"], plain["confidence"])
        self.assertEqual(supported["language"], "mixed")

    def test_language_und_when_nothing_matched(self):
        result = classify(["Weekly lithology summary"])
        self.assertEqual((result["status"], result["language"]), ("UNSUPPORTED", "und"))

    def test_vendor_keywords(self):
        for line, vendor in (("Peloton WellView export", "wellview"), ("Landmark OpenWells", "openwells"),
                             ("Tập đoàn Dầu khí Việt Nam", "pvn"), ("PETROVIETNAM", "pvn")):
            result = classify(["Daily Drilling Report", line])
            self.assertEqual(result["vendor"], vendor, line)
        self.assertEqual(classify(["Daily Drilling Report"], rimbase_page=True)["vendor"], "rimbase")
        self.assertIsNone(classify(["Daily Drilling Report"], rimbase_page=False)["vendor"])

    def test_title_words_inside_a_sentence_are_not_a_title(self):
        result = classify(["Daily report of the mud logger shows gas peaks while drilling"])
        self.assertEqual(result["status"], "UNSUPPORTED")
        self.assertIn("no_title_phrase", result["reasons"])

    def test_two_family_titles_are_ambiguous(self):
        result = classify(["Daily Drilling Report", "End of Well Report"])
        self.assertEqual((result["status"], result["family"], result["document_type"]), ("AMBIGUOUS", "unknown", None))

    def test_empty_input_is_a_parsing_failure(self):
        for lines in ([], ["", "   "]):
            result = classify(lines)
            self.assertEqual((result["status"], result["reasons"]), ("PARSING_FAILURE", ["no_header_text"]))

    def test_deterministic(self):
        lines = ["Daily Drilling Report", "Report No: 1", "Rig: X"]
        self.assertEqual(json.dumps(classify(lines), sort_keys=True), json.dumps(classify(list(lines)), sort_keys=True))

    def test_title_phrase_split_at_a_wide_gap(self):
        """Addendum R3-2: a title and a company name on one row are separate phrases only when the gap is wide."""
        wide = boxed_row([(20, "Daily Drilling Report"), (400, "Geothermal Resource Group")])
        self.assertEqual(tp.row_phrases(wide, PROFILES["classifier"]["title_phrase_gap_em"]),
                         ["Daily Drilling Report", "Geothermal Resource Group"])
        self.assertEqual((classify([wide])["status"], classify([wide])["family"]), ("SUPPORTED", "ddr"))
        narrow = boxed_row([(20, "Daily Drilling Report Geothermal Resource Group")])
        self.assertEqual(classify([narrow])["status"], "UNSUPPORTED")

    def test_configured_gap_lies_between_the_measured_gaps(self):
        """The measured appx 27 page 1 gaps (T/ws4-title-gap-probe.txt): 0.25 em inside the title, 13.95 em to the company."""
        self.assertTrue(0.25 < PROFILES["classifier"]["title_phrase_gap_em"] < 13.95)


class ConfigTests(unittest.TestCase):
    def test_profile_config_rejects_unknown_or_missing_keys(self):
        broken = copy.deepcopy(PROFILES)
        broken["classifier"]["extra"] = 1
        with self.assertRaises(ValueError):
            tp.validate_profiles(broken)
        broken = copy.deepcopy(PROFILES)
        del broken["profiles"]["rimbase_ddr"]["governs"]
        with self.assertRaises(ValueError):
            tp.validate_profiles(broken)
        broken = copy.deepcopy(PROFILES)
        broken["profiles"]["rimbase_ddr"]["governs"] = ["table_rules.casing"]
        with self.assertRaises(ValueError):
            tp.validate_profiles(broken)

    def test_content_typing_and_evidence_routing_cannot_be_combined(self):
        both = dict(copy.deepcopy(K1), content_document_type=True, evidence_routing=True)
        with self.assertRaisesRegex(ValueError, "content_document_type and evidence_routing cannot be combined"):
            validate_k1_config(both)
        validate_k1_config(dict(copy.deepcopy(K1), content_document_type=True))
        validate_k1_config(dict(copy.deepcopy(K1), evidence_routing=True))

    def test_template_profiles_option_shape(self):
        good = {"enforce": True, "config": "configs/corpus/template_profiles.json"}
        validate_k1_config(dict(copy.deepcopy(K1), template_profiles=good))
        for bad in ({"enforce": True}, {"enforce": "yes", "config": good["config"]}, {"enforce": False, "config": ""}):
            with self.assertRaises(ValueError):
                validate_k1_config(dict(copy.deepcopy(K1), template_profiles=bad))

    def test_rules_name_no_document_ids_pages_or_wells(self):
        """Rule code and config hold keywords only; nothing names a demo document, page number or well."""
        text = (ROOT / "configs/corpus/template_profiles.json").read_text(encoding="utf-8").lower()
        text += (ROOT / "src/graph_builder/corpus/template_profiles.py").read_text(encoding="utf-8").lower()
        for needle in ("gdr", "ak-3", "appx", "68-32", "56-32", "akutan"):
            self.assertNotIn(needle, text)


# ---------------------------------------------------------------------------------------------------- profile


class PageProfileTests(unittest.TestCase):
    def matching(self, synthetic, minimum_share):
        form = extract_from(synthetic, minimum_share=minimum_share)
        return bool(form and form["method"] == "rimbase_template")

    def test_profile_match_equals_the_forms_header_gate(self):
        for synthetic, share in ((form_layer(), 0.4), (form_layer(), 0.9),
                                 (dict(form_layer(), text="Weather only"), 0.4),
                                 (dict(form_layer(), text="Daily Operations Summary Report"), 0.4)):
            profile = tp.page_profile(synthetic, TEMPLATE_LABELS, share, PROFILE)
            self.assertEqual(profile["match"], self.matching(synthetic, share), (synthetic["text"], share))
        self.assertTrue(tp.page_profile(dict(form_layer(), text="Daily Operations Summary Report"), TEMPLATE_LABELS, 0.4,
                                        PROFILE)["match"])

    def test_no_text_layer_is_not_evaluated(self):
        profile = tp.page_profile(None, TEMPLATE_LABELS, 0.4, PROFILE, page=3)
        self.assertEqual((profile["match"], profile["reasons"]), (None, ["no_text_layer"]))

    def test_label_poor_page_does_not_match(self):
        plain = forms_layer([word("Some", 10, 40, 0), word("prose", 42, 80, 0)])
        self.assertFalse(tp.page_profile(plain, TEMPLATE_LABELS, 0.4, PROFILE)["match"])


class ReportSpanTests(unittest.TestCase):
    def test_continuation_page_without_context_joins_the_report(self):
        spans = tp.report_spans({1: True, 2: False}, {1: {"well": "W-1", "report_date": "01-Jan-20"}, 2: None}, SPAN)
        self.assertEqual(spans[2], {"match_basis": "report_continuation", "header_page": 1})
        self.assertEqual(spans[1], {"match_basis": "header_page", "header_page": 1})

    def test_changed_report_date_ends_the_report(self):
        spans = tp.report_spans({1: True, 2: False}, {1: {"report_date": "01-Jan-20"}, 2: {"report_date": "02-Jan-20"}}, SPAN)
        self.assertEqual(spans[2], {"match_basis": "none", "reason": "report_context_changed"})

    def test_page_beyond_max_continuation_pages(self):
        header = {1: True, 2: False, 3: False, 4: False, 5: False}
        spans = tp.report_spans(header, {}, SPAN)
        self.assertEqual(spans[4]["match_basis"], "report_continuation")
        self.assertEqual(spans[5], {"match_basis": "none", "reason": "beyond_max_continuation_pages"})

    def test_first_page_without_header_and_ocr_page_end_the_span(self):
        spans = tp.report_spans({1: False, 2: True, 3: None, 4: False}, {}, SPAN)
        self.assertEqual(spans[1], {"match_basis": "none", "reason": "no_preceding_header"})
        self.assertEqual(spans[3], {"match_basis": "none", "reason": "no_text_layer"})
        self.assertEqual(spans[4], {"match_basis": "none", "reason": "no_preceding_header"})

    def test_printed_context_with_the_k1_patterns(self):
        context = json.loads((ROOT / "configs/corpus/k1.json").read_text(encoding="utf-8"))["report_context"]
        found = tp.printed_context("Daily Drilling Report\nWell ID: X-7 Report For 03-Feb-21", context)
        self.assertEqual(found, {"well": "X-7", "report_date": "03-Feb-21"})
        self.assertIsNone(tp.printed_context("Weather Information Sky Condition: Clear", context))

    def test_decisions_counts_and_skip_findings(self):
        spans = {1: {"match_basis": "header_page", "header_page": 1}, 2: {"match_basis": "none", "reason": "no_preceding_header"}}
        profiles = {n: {"match": n == 1, "label_share": 1.0 if n == 1 else 0.0} for n in (1, 2)}
        record = tp.decisions(profiles, spans, {"forms.template": {1: 1}, "form_blocks.block_only": {2: 1}}, mode="observe",
                              profile_name="rimbase_ddr", governs=PROFILE["governs"])
        self.assertEqual(record["counts"]["form_blocks.block_only"], {"fired_in_span": 0, "fired_outside_span": 1})
        self.assertEqual(record["counts"]["table_rules.operations_summary"], "not_run")
        self.assertEqual(record["outside_span_pages"]["form_blocks.block_only"], [2])
        self.assertEqual(tp.skip_findings(spans, ["form_blocks.block_only"]),
                         [{"rule": "form_blocks.block_only", "page": 2, "status": "UNSUPPORTED",
                           "reason": "template_profile_mismatch", "match_basis": "none", "detail": "no_preceding_header"}])


class ClassifyPdfTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def test_header_rows_come_from_the_upright_top_third(self):
        pdf = text_pdf(self.tmp / "a.pdf", [[(20, 770, "Daily Drilling Report"), (20, 100, "End of Well Report")]])
        result = tp.classify_pdf(pdf, [{"page": 1, "mode": "text"}], PROFILES)
        self.assertEqual((result["status"], result["family"], result["page"]), ("SUPPORTED", "ddr", 1))

    def test_rotated_page_is_read_upright(self):
        # /Rotate 90 page whose content is drawn sideways: the upright reading frame puts the title back on top.
        pdf = text_pdf(self.tmp / "r.pdf", [[(20, 770, "End of Well Report")]], rotate=90)
        result = tp.classify_pdf(pdf, [{"page": 1, "mode": "text"}], PROFILES)
        self.assertEqual((result["status"], result["family"]), ("SUPPORTED", "eowr"))

    def test_empty_page_and_ocr_only_documents_are_parsing_failures(self):
        pdf = text_pdf(self.tmp / "e.pdf", [[]])
        result = tp.classify_pdf(pdf, [{"page": 1, "mode": "text"}], PROFILES)
        self.assertEqual((result["status"], result["reasons"]), ("PARSING_FAILURE", ["no_header_text"]))
        result = tp.classify_pdf(pdf, [{"page": 1, "mode": "ocr"}], PROFILES)
        self.assertEqual((result["status"], result["reasons"]), ("PARSING_FAILURE", ["no_header_text"]))

    def test_reader_error_is_recorded(self):
        pdf = text_pdf(self.tmp / "x.pdf", [[(20, 770, "Daily Drilling Report")]])
        result = tp.classify_pdf(pdf, [{"page": 1, "mode": "text"}], PROFILES,
                                 read_page=lambda n: (_ for _ in ()).throw(RuntimeError("broken")))
        self.assertEqual((result["status"], result["reasons"]), ("PARSING_FAILURE", ["reader_error"]))
        self.assertIn("RuntimeError", result["detail"])


# ---------------------------------------------------------------------------------------------------- K1 build


HEADER_PAGE = [(20, 970, "Daily Drilling Report"), (420, 970, "Example Operator Co"), (20, 950, "Well ID: W-9"),
               (300, 950, "Report For 01-Jan-20"), (20, 930, "Days On Location: 3"), (20, 700, "Operations Summary")]
WEATHER_PAGE = [(245, 900, "Weather Information"),
                (20, 880, "Sky Condition:"), (130, 880, "Clear"), (320, 880, "Visibility:"), (420, 880, "10"),
                (20, 865, "Air Temperature:"), (130, 865, "55 degF"), (320, 865, "Wind Gusts:"), (420, 865, "6"),
                (20, 850, "Wind Speed/Dir:"), (130, 850, "4 / SE")]
SMALL_TEMPLATE = {"labels": {"Well ID:": {"direction": "right_then_below"}, "Report For": {"direction": "right_then_below"},
                             "Days On Location:": {"direction": "right_then_below"}}}


class BuildCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.corpus = Corpus.create(self.root / "corpus", load_config(ROOT / "configs/corpus/default.json"))
        self.fingerprint = make_fingerprint(self.corpus.config, {})
        patcher = patch("graph_builder.corpus.ocr_engines.engine_fingerprint", return_value=OCR)
        patcher.start()
        self.addCleanup(patcher.stop)
        template = self.root / "template.json"
        template.write_text(json.dumps(SMALL_TEMPLATE), encoding="utf-8")
        self.config = copy.deepcopy(K1)
        self.config["forms"]["template"] = str(template)  # absolute: REPO / absolute path is the path itself

    def add(self, doc_id: str, pages: list[list[tuple[int, int, str]]]) -> None:
        pdf = text_pdf(self.root / f"{doc_id}.pdf", pages, height=1000)
        status, detail = self.corpus.add_file(pdf, doc_id=doc_id, license_id="CC-BY-4.0", license_url="https://example.org/l")
        self.assertEqual(status, "added", detail)
        document = make_document(len(pages))
        for number in range(1, len(pages) + 1):
            add_text(document, f"Passage on page {number}.", page=number)
        doc = next(d for d in self.corpus.documents() if d["doc_id"] == doc_id)
        analysis = [SimpleNamespace(to_dict=lambda n=n: {"page": n, "mode": "text", "reasons": ["text_layer_ok"]})
                    for n in range(1, len(pages) + 1)]
        meta = {"mode": "text", "pages": (1, len(pages)), "status": "success", "seconds": 1.0, "confidence": {}, "errors": []}
        with patch("graph_builder.corpus.process.analyze_pdf", return_value=analysis), \
                patch("graph_builder.corpus.process.convert_segment", return_value=(document, meta)):
            process_document(str(self.corpus.root), doc, self.corpus.config, self.fingerprint, OCR, "models")
        self.corpus.record_job(doc_id, self.fingerprint, "done", None, "start", 1.0, {})

    def export(self, name: str, config: dict | None = None) -> dict:
        return export_k1(self.corpus, name, Path("models"), validate_k1_config(copy.deepcopy(config or self.config)))

    def enforce_config(self) -> dict:
        return dict(copy.deepcopy(self.config),
                    template_profiles={"enforce": True, "config": "configs/corpus/template_profiles.json"})


class ObserveModeTests(BuildCase):
    def test_default_records_without_applying_and_reports_would_apply(self):
        self.add("sample-report", [HEADER_PAGE])
        self.add("w9_dailyreport", [HEADER_PAGE + [(20, 600, "Second copy.")]])  # other bytes: the corpus keeps one copy per sha256
        result = self.export("one")
        other, typed = result["content_classification"]["sample-report"], result["content_classification"]["w9_dailyreport"]
        self.assertEqual((other["status"], other["applied"], other["would_apply"], other["agrees_with_filename_rule"]),
                         ("SUPPORTED", False, True, None))
        self.assertEqual(other["vendor"], "rimbase")  # page 1 matches the rimbase_ddr header gate
        self.assertEqual((typed["applied"], typed["would_apply"], typed["agrees_with_filename_rule"]), (False, False, True))
        files = {row["doc_id"]: row["document_type"] for row in read_jsonl(Path(result["export"]) / "files.jsonl")}
        self.assertEqual(files, {"sample-report": "other", "w9_dailyreport": "daily_report"})
        decisions = result["template_decisions"]["w9_dailyreport"]
        self.assertEqual((decisions["status"], decisions["mode"]), ("OK", "observe"))
        self.assertEqual(decisions["counts"]["match_basis"], {"header_page": 1, "report_continuation": 0, "none": 0})

    def test_opt_in_content_typing_changes_an_other_document_only_when_supported(self):
        self.add("sample-report", [HEADER_PAGE])
        self.add("plain-notes", [[(20, 970, "Meeting notes"), (20, 900, "Nothing to classify here.")]])
        result = self.export("one", dict(copy.deepcopy(self.config), content_document_type=True))
        files = {row["doc_id"]: row["document_type"] for row in read_jsonl(Path(result["export"]) / "files.jsonl")}
        self.assertEqual(files, {"sample-report": "daily_report", "plain-notes": "other"})
        self.assertEqual(result["document_type_findings"]["sample-report"]["document_type_source"], "content_header")
        self.assertTrue(result["content_classification"]["sample-report"]["applied"])
        self.assertEqual(result["content_classification"]["plain-notes"]["status"], "UNSUPPORTED")
        self.assertFalse(result["content_classification"]["plain-notes"]["applied"])

    def test_observer_block_does_not_change_release_bytes(self):
        self.add("w9_dailyreport", [HEADER_PAGE, WEATHER_PAGE])
        with_observer = Path(self.export("one")["export"])
        with patch("graph_builder.corpus.k1_build.observe_templates", return_value=({}, {})):
            without = Path(self.export("two")["export"])
        self.assertEqual((with_observer / "SHA256SUMS").read_bytes(), (without / "SHA256SUMS").read_bytes())

    def test_observer_failure_is_recorded_not_raised(self):
        self.add("w9_dailyreport", [HEADER_PAGE])
        with patch("graph_builder.corpus.template_profiles.profile_spans", side_effect=RuntimeError("boom")):
            result = self.export("one")
        self.assertEqual(result["template_decisions"]["w9_dailyreport"]["status"], "PARSING_FAILURE")
        self.assertEqual(result["template_decisions"]["w9_dailyreport"]["reason"], "profile_error")


class EnforceModeTests(BuildCase):
    def block_only_pages(self, result: dict, doc_id: str) -> list[int]:
        return sorted(row["page"] for row in read_jsonl(Path(result["export"]) / "forms.jsonl")
                      if row["doc_id"] == doc_id and row["method"] == "generic"
                      and any(f["key"] == "Sky Condition:" for f in row["fields"]))

    def test_block_only_form_kept_on_a_continuation_page(self):
        self.add("w9_dailyreport", [HEADER_PAGE, WEATHER_PAGE])
        default = self.export("one")
        enforced = self.export("two", self.enforce_config())
        self.assertEqual(self.block_only_pages(default, "w9_dailyreport"), [2])
        self.assertEqual(self.block_only_pages(enforced, "w9_dailyreport"), [2])
        record = enforced["template_decisions"]["w9_dailyreport"]
        self.assertEqual(record["mode"], "enforce")
        self.assertEqual(record["pages"][1]["match_basis"], "report_continuation")
        self.assertEqual(record["skipped"], [])
        self.assertEqual(record["counts"]["form_blocks.block_only"], {"fired_in_span": 1, "fired_outside_span": 0})

    def test_block_only_form_dropped_outside_every_report_with_a_finding(self):
        self.add("w9_dailyreport", [WEATHER_PAGE])
        default = self.export("one")
        enforced = self.export("two", self.enforce_config())
        self.assertEqual(self.block_only_pages(default, "w9_dailyreport"), [1])
        self.assertEqual(default["template_decisions"]["w9_dailyreport"]["counts"]["form_blocks.block_only"],
                         {"fired_in_span": 0, "fired_outside_span": 1})
        self.assertEqual(self.block_only_pages(enforced, "w9_dailyreport"), [])
        skipped = enforced["template_decisions"]["w9_dailyreport"]["skipped"]
        self.assertIn({"rule": "form_blocks.block_only", "page": 1, "status": "UNSUPPORTED",
                       "reason": "template_profile_mismatch", "match_basis": "none", "detail": "no_preceding_header"}, skipped)
        # generic Docling output stays: the page's text chunk is still in the release
        chunks = list(read_jsonl(Path(enforced["export"]) / "chunks.jsonl"))
        self.assertTrue(any("Passage on page 1." in chunk["text"] for chunk in chunks))


# ---------------------------------------------------------------------------------------------------- offline guard


def args(**fields) -> SimpleNamespace:
    base = dict(command="status", corpus=None, paths=[], out=None, sidecar_out=None, release=None, url=None,
                sidecars=True, offline=True, offline_config=None)
    return SimpleNamespace(**dict(base, **fields))


def config(**changes) -> dict:
    return dict(offline_guard.load_offline_config(), **changes)


class GuardTests(unittest.TestCase):
    def guard(self, namespace=None, settings=None, runner=None) -> offline_guard.OfflineReport:
        report = offline_guard.apply_early(namespace or args(), settings or config(),
                                           **({"runner": runner} if runner else {}))
        self.addCleanup(report.restore)
        return report

    def test_flag_off_changes_nothing(self):
        before = (socket.socket.connect, socket.create_connection, socket.getaddrinfo, dict(os.environ))
        report = self.guard(args(offline=False))
        self.assertFalse(report.active)
        self.assertEqual(before, (socket.socket.connect, socket.create_connection, socket.getaddrinfo, dict(os.environ)))

    def test_config_flag_activates_without_the_cli_flag(self):
        report = self.guard(args(offline=False), config(offline_nda_mode=True))
        self.assertEqual((report.active, report.source), (True, "offline_nda_mode"))

    def test_env_set_and_restored(self):
        keys = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "DISABLE_MODEL_SOURCE_CHECK")
        before = {key: os.environ.get(key) for key in keys}
        report = offline_guard.apply_early(args(), config())
        try:
            self.assertEqual({key: os.environ[key] for key in keys},
                             {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "DISABLE_MODEL_SOURCE_CHECK": "True"})
        finally:
            report.restore()
        self.assertEqual({key: os.environ.get(key) for key in keys}, before)

    def test_outbound_connect_and_lookup_blocked_loopback_allowed(self):
        self.guard()
        with self.assertRaises(offline_guard.OfflineViolation):
            socket.create_connection(("192.0.2.1", 80), timeout=1)
        with self.assertRaises(offline_guard.OfflineViolation):
            socket.getaddrinfo("example.com", 80)
        raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(raw.close)
        with self.assertRaises(offline_guard.OfflineViolation):
            raw.connect(("192.0.2.1", 80))
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        left.sendall(b"ok")
        self.assertEqual(right.recv(2), b"ok")

    def test_loopback_blocked_too_when_not_allowed(self):
        self.guard(settings=config(allow_loopback=False))
        with self.assertRaises(offline_guard.OfflineViolation):
            socket.create_connection(("127.0.0.1", 9), timeout=1)

    def test_restore_puts_the_original_functions_back(self):
        originals = (socket.socket.__dict__.get("connect"), socket.create_connection, socket.getaddrinfo)
        report = offline_guard.apply_early(args(), config())
        self.assertIsNot(socket.getaddrinfo, originals[2])
        report.restore()
        self.assertEqual(originals, (socket.socket.__dict__.get("connect"), socket.create_connection, socket.getaddrinfo))

    def test_network_commands_refused(self):
        self.assertEqual(self.guard(args(command="models")).fatal, offline_guard.NETWORK_REFUSED)
        self.assertEqual(self.guard(args(command="add", url="https://example.org/a.pdf")).fatal, offline_guard.NETWORK_REFUSED)

    def test_gitignore_status_from_git_exit_codes(self):
        inside = ROOT / "data/interim/x"
        for code, status in ((0, "ignored"), (1, "not_ignored"), (128, "gitignore_unknown")):
            runner = lambda *a, code=code, **k: SimpleNamespace(returncode=code)  # noqa: E731
            self.assertEqual(offline_guard.ignore_status(inside, runner=runner), status)
        def timeout(*a, **k):
            raise subprocess.TimeoutExpired("git", 10)
        self.assertEqual(offline_guard.ignore_status(inside, runner=timeout), "gitignore_unknown")
        def missing(*a, **k):
            raise FileNotFoundError("git")
        self.assertEqual(offline_guard.ignore_status(inside, runner=missing), "gitignore_unknown")
        never = lambda *a, **k: self.fail("git must not run for a path outside the repository")  # noqa: E731
        self.assertEqual(offline_guard.ignore_status(Path(tempfile.gettempdir()) / "nda", runner=never), "outside_repository")

    @unittest.skipUnless(subprocess.run(["git", "--version"], capture_output=True).returncode == 0, "git not available")
    def test_real_git_check_on_an_ignored_data_path(self):
        self.assertEqual(offline_guard.ignore_status(ROOT / "data/interim/x"), "ignored")
        self.assertEqual(offline_guard.ignore_status(ROOT / "tests/nda-corpus-not-ignored"), "not_ignored")

    def test_unignored_path_is_fatal_or_a_warning(self):
        not_ignored = lambda *a, **k: SimpleNamespace(returncode=1)  # noqa: E731
        fatal = self.guard(args(command="k1", corpus=ROOT / "tests/nda"), runner=not_ignored)
        self.assertIn("is not git-ignored", fatal.fatal)
        warned = self.guard(args(command="k1", corpus=ROOT / "tests/nda"), config(unignored_path_action="warn"), not_ignored)
        self.assertIsNone(warned.fatal)
        self.assertTrue(any("is not git-ignored" in message for message in warned.messages))
        unknown = lambda *a, **k: SimpleNamespace(returncode=128)  # noqa: E731
        self.assertIn("cannot confirm", self.guard(args(command="k1", corpus=ROOT / "tests/nda"), runner=unknown).fatal)

    def test_default_sidecar_output_root_is_checked(self):
        report = self.guard(args(command="k1", corpus=Path(tempfile.gettempdir()) / "c"),
                            runner=lambda *a, **k: SimpleNamespace(returncode=0))
        self.assertIn({"argument": "default_out", "path": "data/interim/qa", "status": "ignored"}, report.paths)

    def test_refused_corpus_path_leaves_no_logs_folder(self):
        from graph_builder.corpus.__main__ import main
        target = ROOT / "tests" / "nda-corpus-not-ignored"
        before = socket.getaddrinfo
        with patch("graph_builder.corpus.offline_guard.subprocess.run", return_value=SimpleNamespace(returncode=1)), \
                patch("sys.stderr") as stderr:
            code = main(["process", str(target), "--offline"])
        self.assertEqual(code, 1)
        self.assertFalse(target.exists())  # refused before setup_logging could create <corpus>/logs/
        self.assertIn("FAIL: offline mode", "".join(call.args[0] for call in stderr.write.call_args_list))
        self.assertIs(socket.getaddrinfo, before)

    def test_cli_refuses_models_and_add_url(self):
        from graph_builder.corpus.__main__ import main
        with patch("sys.stderr"), patch("graph_builder.corpus.ocr_engines.download_models") as download:
            self.assertEqual(main(["models", "--offline"]), 1)
            self.assertEqual(main(["add", str(Path(tempfile.gettempdir()) / "nda-c"), "--url", "https://example.org/a.pdf",
                                   "--offline"]), 1)
        download.assert_not_called()

    def test_main_restores_sockets_after_running(self):
        from graph_builder.corpus.__main__ import main
        before = socket.getaddrinfo
        with patch("sys.stderr"):
            main(["models", "--offline"])
        self.assertIs(socket.getaddrinfo, before)

    def test_preflight_lists_missing_files_and_never_assumes_ok(self):
        with tempfile.TemporaryDirectory() as models:
            def absent(repo_id, revision=None):
                raise LookupError(repo_id)
            entries = offline_guard.preflight({"ocr": {"engine": "rapidocr"}}, Path(models), config(),
                                              docling_version="2.141.0", local_snapshot=absent)
            ocr = [e for e in entries if e["check"] == "ocr_model"]
            self.assertTrue(ocr and all(e["status"] == "missing" for e in ocr))
            self.assertEqual([e["status"] for e in entries if e["check"] == "docling_weights"], ["missing", "missing"])
            self.assertEqual(next(e for e in entries if e["check"] == "docling_version")["status"], "ok")
            self.assertTrue(offline_guard.missing_weights(entries))
            empty = config(preflight={"ocr_models": False, "docling_models": {"hf_repos": [], "artifacts_path": None,
                                                                            "docling_version": None}})
            entries = offline_guard.preflight({}, Path(models), empty, docling_version="2.141.0")
            self.assertEqual({e["check"]: e["status"] for e in entries},
                             {"docling_weights": "UNKNOWN", "docling_version": "UNKNOWN"})

    def test_process_stops_on_missing_weights(self):
        from graph_builder.corpus.__main__ import main
        with tempfile.TemporaryDirectory() as tmp:
            corpus = Path(tmp) / "corpus"
            Corpus.create(corpus, load_config(ROOT / "configs/corpus/default.json"))
            with patch("graph_builder.corpus.process.run") as run:
                code = main(["process", str(corpus), "--models", str(Path(tmp) / "no-models"), "--offline"])
            for handler in list(__import__("logging").getLogger().handlers):  # release the log file inside tmp
                if getattr(handler, "corpus_cli", False):
                    __import__("logging").getLogger().removeHandler(handler)
                    handler.close()
        self.assertEqual(code, 1)
        run.assert_not_called()

    def test_offline_config_file_is_valid_and_off_by_default(self):
        settings = offline_guard.load_offline_config()
        self.assertFalse(settings["offline_nda_mode"])
        self.assertTrue(settings["preflight"]["docling_models"]["hf_repos"])
        broken = dict(settings, extra=True)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            path.write_text(json.dumps(broken), encoding="utf-8")
            with self.assertRaises(ValueError):
                offline_guard.load_offline_config(path)


if __name__ == "__main__":
    unittest.main()
