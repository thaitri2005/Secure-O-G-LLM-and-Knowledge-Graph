"""Cross-track K1 integration (WS2, design 3.2): one small Track A package read the way Track B and Track C read it.

Offline and CPU only. A two-document corpus is built in a temporary folder: a RIMBase-style daily report whose page 1
is a header form written with positioned text, and a blank end-of-well report. The Docling conversion is replaced by a
prepared document (the pattern of ``test_corpus_k1.add_sample``); every other step is the real code: ``k1`` through the
command line with the default ``configs/corpus/k1.json`` (so the metadata sidecars are written on the ``k1`` path), then
the K1 v1 package validator, Track B's compatibility checks and readers (``graphrag`` imported read-only), Track C's
store comparison and its v0 chunk checker (``platform/`` loaded read-only), the sidecar consumer rule and the
evaluator's sidecar seam.

``MiniRealReleaseTests`` repeats the Track B checks that need the real AK-3 documents on ``TRACK_A_K1_RELEASE`` or
``data/interim/k1/demo-v2`` and skips with a reason when neither exists. The daily-report check and the 161-event count
are facts of demo-v2, so they run only on ``data/interim/k1/demo-v2``; another release runs the event check only when
``TRACK_A_K1_EXPECT_EVENTS`` gives its expected count.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from docling_core.types.doc import DocItemLabel

from graph_builder.corpus import forms as forms_module
from graph_builder.corpus import sidecars
from graph_builder.corpus.__main__ import main as corpus_main
from graph_builder.corpus.catalog import Corpus
from graph_builder.corpus.config import fingerprint as make_fingerprint, load_config
from graph_builder.corpus.k1_validate import TOLERANCE, summary
from graph_builder.corpus.process import process_document
from test_chunking import add_table, add_text, make_document
from test_corpus_k1 import OCR, add_sample
from test_corpus_section_context import text_pdf

ROOT = Path(__file__).resolve().parents[1]
K1_CONFIG_PATH = ROOT / "configs/corpus/k1.json"
K1_CONFIG = json.loads(K1_CONFIG_PATH.read_text(encoding="utf-8"))
TEMPLATE = json.loads((ROOT / K1_CONFIG["forms"]["template"]).read_text(encoding="utf-8"))
DAILY = "mini-dailyreport-0a1b2c3d"
EOWR = "mini_eowr"
WELL, DATE = "MINI-1", "01-Jan-26"
COST_LABEL, COST_VALUE = "Daily Cost / Mud ($):", "1,250 / 0"
# The five message classes the K1 v0 chunk checker gives on a K1 v1 package (T/baseline-platform-validate-chunks.txt).
V0_MESSAGES = (r"^chunk_id: '.*' does not match ", r"^chunk_id does not start with its doc_id ",
               r"^table_id: '.*' does not match ", r"^table_id does not start with its doc_id ",
               r"^type: 'form' is not one of ")
HASH_KEYS = ("rules_sha256", "release_identity", "sha256")


def load_module(name: str, path: Path) -> ModuleType:
    """Import a file read-only under its own module name (``platform`` would shadow the standard library)."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def tree_hashes(directory: Path) -> dict[str, str]:
    return {p.relative_to(directory).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(directory.rglob("*")) if p.is_file()}


def pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def letters(index: int) -> str:
    """``v`` + base-26 letters: a value with no digit, so no well or date pattern can match it."""
    out = ""
    while True:
        index, rest = divmod(index, 26)
        out = chr(ord("a") + rest) + out
        if index == 0:
            return "v" + out
        index -= 1


def right_reading_labels() -> list[str]:
    """Template labels whose configured direction reads the value to the right on the same row (addendum R3-16)."""
    return [key for key, spec in TEMPLATE["labels"].items() if spec["direction"] == "right_then_below"]


def header_page() -> list[tuple[int, int, str]]:
    labels = right_reading_labels()
    half = (len(labels) + 1) // 2
    lines = []
    for index, label in enumerate(labels):
        column, row = divmod(index, half)
        x, y = 20 + 290 * column, 970 - 14 * row
        value = {"Well ID:": WELL, "Well Name:": WELL, "Report For": DATE, COST_LABEL: COST_VALUE}.get(label, letters(index))
        lines.append((x, y, pdf_text(label)))
        lines.append((int(x + 0.6 * 12 * len(label) + 20), y, pdf_text(value)))
    lines.append((20, 970 - 14 * half - 30, "Operations Summary"))
    return lines


def add_prepared_sample(corpus: Corpus, pdf_path: Path, doc_id: str, fingerprint: str, document) -> None:
    """Add an existing PDF and record a prepared Docling document as its conversion (``add_sample``'s patching)."""
    status, detail = corpus.add_file(pdf_path, doc_id=doc_id, license_id="CC-BY-4.0",
                                     license_url="https://creativecommons.org/licenses/by/4.0/")
    assert status == "added", detail
    doc = next(d for d in corpus.documents() if d["doc_id"] == doc_id)
    pages = len(document.pages)
    analysis = [SimpleNamespace(to_dict=lambda n=n: {"page": n, "mode": "text", "reasons": ["text_layer_ok"]})
                for n in range(1, pages + 1)]
    meta = {"mode": "text", "pages": (1, pages), "status": "success", "seconds": 1.0, "confidence": {}, "errors": []}
    with patch("graph_builder.corpus.process.analyze_pdf", return_value=analysis), \
            patch("graph_builder.corpus.process.convert_segment", return_value=(document, meta)):
        process_document(str(corpus.root), doc, corpus.config, fingerprint, OCR, "models")
    corpus.record_job(doc_id, fingerprint, "done", None, "start", 1.0, {})


def close_cli_log_handlers() -> None:
    root = logging.getLogger()
    for handler in [h for h in root.handlers if getattr(h, "corpus_cli", False)]:
        root.removeHandler(handler)
        handler.close()


def run_cli(*arguments: str) -> tuple[int, dict | None]:
    stdout = io.StringIO()
    with contextlib.redirect_stdout(stdout):
        code = corpus_main(list(arguments))
    close_cli_log_handlers()
    lines = stdout.getvalue().splitlines()
    return code, next((json.loads(line[line.index("{"):]) for line in reversed(lines) if "{" in line), None)


def strings(value) -> list[str]:
    """Every string value of a parsed row, hash-valued fields removed (addendum R3-14)."""
    if isinstance(value, dict):
        return [s for k, v in value.items() if not any(k.startswith(h) for h in HASH_KEYS) for s in strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in strings(v)]
    return [value] if isinstance(value, str) else []


FIXTURE: dict = {}  # built by the first MiniCorpusCase class that runs, removed by tearDownModule


def release_fixture(state: dict) -> None:
    close_cli_log_handlers()
    state["patcher"].stop()
    state["temporary"].cleanup()


def build_fixture() -> dict:
    temporary = tempfile.TemporaryDirectory()
    root = Path(temporary.name)
    patcher = patch("graph_builder.corpus.ocr_engines.engine_fingerprint", return_value=OCR)
    patcher.start()
    state = {"temporary": temporary, "patcher": patcher, "root": root}
    previous_cwd = Path.cwd()
    try:
        try:
            corpus = Corpus.create(root / "corpus", load_config(ROOT / "configs/corpus/default.json"))
            fingerprint = make_fingerprint(corpus.config, {})
            pdf1 = text_pdf(root / f"{DAILY}.pdf", [
                header_page(),
                [(20, 970, f"Well ID: {WELL}"), (20, 950, f"Report For {DATE}"), (20, 900, "Drilled ahead to section TD."),
                 (20, 880, "Circulated and conditioned mud.")]], width=600, height=1000)
            document = make_document(2)
            add_text(document, "Overview", label=DocItemLabel.SECTION_HEADER)
            add_text(document, "First passage on page one.")
            add_table(document, rows=4)
            add_text(document, "Second passage on page two.", page=2)
            add_prepared_sample(corpus, pdf1, DAILY, fingerprint, document)
            add_sample(corpus, root, EOWR, fingerprint)
            os.chdir(root)  # the k1 command writes its default sidecar folder relative to the cwd
            code, result = run_cli("k1", str(corpus.root), "--name", "mini", "--models", "models",
                                   "--k1-config", str(K1_CONFIG_PATH))
            assert code == 0, result
            release = Path(result["export"]).resolve()
            standalone = root / "standalone"
            code, standalone_result = run_cli("sidecars", str(corpus.root), "--release", str(release),
                                              "--out", str(standalone))
            assert code == 0, standalone_result
            no_corpus = root / "standalone-no-corpus"
            code, no_corpus_result = run_cli("sidecars", "--release", str(release), "--out", str(no_corpus))
            assert code == 0, no_corpus_result
        finally:
            os.chdir(previous_cwd)
    except BaseException:
        release_fixture(state)
        raise
    rows = {name: read_jsonl(release / f"{name}.jsonl")
            for name in ("files", "pages", "parents", "tables", "forms", "chunks")}
    state.update(
        corpus=corpus, pdf1=pdf1, result=result, release=release,
        k1_sidecars=(root / result["sidecars"]["out"]).resolve(), standalone=standalone,
        standalone_result=standalone_result, no_corpus=no_corpus, no_corpus_result=no_corpus_result, rows=rows,
        manifest=json.loads((release / "manifest.json").read_text(encoding="utf-8")),
        file_ids={row["doc_id"]: row["file_id"] for row in rows["files"]},
        page_size={(p["file_id"], p["page"]): (p["width"], p["height"]) for p in rows["pages"]})
    return state


def tearDownModule():
    if FIXTURE:
        release_fixture(FIXTURE)
        FIXTURE.clear()


class MiniCorpusCase(unittest.TestCase):
    """The fixture: corpus, release (k1 path with sidecars) and a standalone sidecar set.

    Built once per module run and shared by the four test classes; the tests read it and write only to their own new
    folders under ``root``.
    """

    @classmethod
    def setUpClass(cls):
        if not FIXTURE:
            FIXTURE.update(build_fixture())
        for name, value in FIXTURE.items():
            setattr(cls, name, value)

    def inside(self, file_id: str, page: int, bbox: list[float]) -> bool:
        width, height = self.page_size[(file_id, page)]
        x0, y0, x1, y1 = bbox
        return (-TOLERANCE <= x0 <= x1 <= width + TOLERANCE) and (-TOLERANCE <= y0 <= y1 <= height + TOLERANCE)


class FixtureTests(MiniCorpusCase):
    def test_fixture_reaches_the_verified_template_form_and_one_report_context(self):
        share = len(right_reading_labels()) / len(TEMPLATE["labels"])
        self.assertGreaterEqual(share, K1_CONFIG["forms"]["minimum_label_share"])
        self.assertIn(COST_LABEL, right_reading_labels())
        form = forms_module.extract_auto(self.pdf1, 1, TEMPLATE, K1_CONFIG["forms"]["minimum_label_share"])
        self.assertEqual((form["verified"], form["method"]), (True, "rimbase_template"))
        self.assertEqual({f["key"]: f["value"] for f in form["fields"]}[COST_LABEL], COST_VALUE)
        counts = self.manifest["counts"]
        self.assertGreaterEqual(sum(c["type"] == "text" for c in self.rows["chunks"]), 1)
        self.assertEqual((counts["files"], counts["tables"], counts["forms"]), (2, 2, 1))
        self.assertGreaterEqual(counts["parents"], 1)
        [k1_form] = self.rows["forms"]
        self.assertEqual((k1_form["file_id"], k1_form["page"], k1_form["verified"]), (self.file_ids[DAILY], 1, True))
        for field in k1_form["fields"]:
            self.assertTrue(self.inside(k1_form["file_id"], 1, field["key_bbox"]), field)
            self.assertTrue(self.inside(k1_form["file_id"], 1, field["value_bbox"]), field)
        self.assertEqual(self.manifest["form_conflicts"], [])
        self.assertFalse([p for p in self.manifest["pages_without_context"] if self.file_ids[DAILY] in json.dumps(p)])
        daily = [c for c in self.rows["chunks"] if c["file_id"] == self.file_ids[DAILY]]
        self.assertTrue(daily)
        for chunk in daily:
            self.assertEqual(chunk["context"], {"report_date": DATE, "well": WELL}, chunk["chunk_id"])


class PackageAndTrackBTests(MiniCorpusCase):
    def test_x1_k1_v1_package_validator_passes(self):
        result = summary(self.release)
        self.assertEqual((result["status"], len(result["errors"])), ("pass", 0), result["errors"][:5])
        self.assertEqual(result["page_rebuild_matches"], result["page_rebuild_total"])
        self.assertEqual(result["page_rebuild_total"], len(self.rows["pages"]))

    def test_x2_track_b_compatibility_logic(self):
        compat = load_module("track_a_cross_track_compat", ROOT / "scripts/check_k1_graphrag_compat.py")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            chunks, loaded = compat.check_load(self.release / "chunks.jsonl")
            tables_ok = compat.check_tables(self.release / "chunks.jsonl")
            compat.report_id_format_gaps(self.rows["chunks"][0]["chunk_id"])  # informational only (design N8)
        self.assertTrue(loaded, output.getvalue())
        self.assertEqual(len(chunks), len(self.rows["chunks"]))
        self.assertTrue(tables_ok, output.getvalue())
        self.assertIn("(5) K1 id-format gaps", output.getvalue())

    def test_x3_graphrag_readers(self):
        from graphrag.data import load_chunks
        from graphrag.ontology import table_rows
        chunks = load_chunks(path=self.release / "chunks.jsonl")
        self.assertEqual([(c.id, c.doc_id) for c in chunks], [(r["chunk_id"], r["doc_id"]) for r in self.rows["chunks"]])
        for table in self.rows["tables"]:
            self.assertTrue(table_rows(table), table["table_id"])


class TrackCStoreTests(MiniCorpusCase):
    def k1_store(self) -> ModuleType:
        try:
            import psycopg  # noqa: F401
            return load_module("track_a_cross_track_k1_store", ROOT / "platform/k1_store.py")
        except ImportError:
            with patch.dict(sys.modules, {"psycopg": ModuleType("psycopg")}):  # stub only while importing
                return load_module("track_a_cross_track_k1_store", ROOT / "platform/k1_store.py")

    def test_x4_store_compare_after_a_json_round_trip(self):
        store = self.k1_store()
        package = self.rows["chunks"]
        stored = [json.loads(json.dumps(row, ensure_ascii=False)) for row in package]  # what JSONB storage keeps
        self.assertEqual(store.compare(stored, package), [])
        changed = copy.deepcopy(stored)
        changed[0]["quality"] = "review" if changed[0]["quality"] != "review" else "ok"
        self.assertEqual(len(store.compare(changed, package)), 1)
        self.assertTrue(store.compare(stored[:-1], package))

    def test_x4_read_chunks_from_a_live_store(self):
        dsn = os.environ.get("PLATFORM_K1_DSN")
        if not dsn:
            self.skipTest("PLATFORM_K1_DSN not set; live store read not attempted")
        try:
            store = load_module("track_a_cross_track_k1_store_live", ROOT / "platform/k1_store.py")
            stored = store.read_chunks(self.release.name, dsn)
        except Exception as error:  # noqa: BLE001 - any connection failure is a skip, not a Track A failure
            self.skipTest(f"no local PostgreSQL at {dsn} (psycopg missing or connection refused): {type(error).__name__}")
        self.assertEqual(store.compare(stored, self.rows["chunks"]), [])

    def test_x5_lossless_round_trip_and_references(self):
        for name, rows in self.rows.items():
            raw = (self.release / f"{name}.jsonl").read_text(encoding="utf-8")
            self.assertEqual([json.loads(json.dumps(r, ensure_ascii=False)) for r in rows], rows, name)
            self.assertEqual(len(rows), self.manifest["counts"][name], name)
            self.assertEqual(len([line for line in raw.splitlines() if line.strip()]), len(rows), name)
        parents = {p["parent_id"] for p in self.rows["parents"]}
        tables = {t["table_id"] for t in self.rows["tables"]}
        forms = {f["form_id"] for f in self.rows["forms"]}
        for chunk in self.rows["chunks"]:
            self.assertIn(chunk["parent_id"], parents, chunk["chunk_id"])
            if chunk["table_id"] is not None:
                self.assertIn(chunk["table_id"], tables, chunk["chunk_id"])
            if chunk["form_id"] is not None:
                self.assertIn(chunk["form_id"], forms, chunk["chunk_id"])
            self.assertIn(chunk["quality"], ("ok", "review"), chunk["chunk_id"])
            self.assertIn(chunk["page"], chunk["pages"])
            for region in chunk["regions"]:
                self.assertTrue(self.inside(chunk["file_id"], region["page"], region["bbox"]), (chunk["chunk_id"], region))
        for table in self.rows["tables"]:
            for part in table["parts"]:
                self.assertTrue(self.inside(table["file_id"], part["page"], part["bbox"]), (table["table_id"], part))
        self.assertEqual({c["type"] for c in self.rows["chunks"]} >= {"text", "table", "form"}, True)

    def test_x6_platform_v0_checker_reports_only_the_known_id_and_type_classes(self):
        checker = load_module("track_a_cross_track_validate_k1", ROOT / "platform/validate_k1.py")
        rows = list(enumerate(self.rows["chunks"], start=1))
        problems = checker.check_rows(rows)
        self.assertTrue(problems)  # the v0 checker rejects K1 v1 ids by design (design 1.5)
        for _, chunk_id, message in problems:
            self.assertTrue(any(re.match(pattern, message) for pattern in V0_MESSAGES), (chunk_id, message))


class SidecarTests(MiniCorpusCase):
    def test_x8_sidecars_bound_complete_and_without_values(self):
        ok, reason, manifest = sidecars.verify_sidecars(self.release, self.k1_sidecars)
        self.assertTrue(ok, reason)
        self.assertEqual(manifest["release"]["sha256sums_sha256"],
                         hashlib.sha256((self.release / "SHA256SUMS").read_bytes()).hexdigest())
        self.assertEqual(manifest["release"]["manifest_identity"], self.manifest["identity"])
        self.assertEqual(manifest["inputs"], {"export_findings": "evaluated", "pdf_signals": "evaluated"})
        security = read_jsonl(self.k1_sidecars / "security_metadata.jsonl")
        expected = sum(len(rows) for rows in self.rows.values())
        self.assertEqual(len(security), expected)
        keys = {"file": "file_id", "parent": "parent_id", "table": "table_id", "form": "form_id", "chunk": "chunk_id"}
        known = {"file": {r["file_id"] for r in self.rows["files"]}, "parent": {r["parent_id"] for r in self.rows["parents"]},
                 "table": {r["table_id"] for r in self.rows["tables"]}, "form": {r["form_id"] for r in self.rows["forms"]},
                 "chunk": {r["chunk_id"] for r in self.rows["chunks"]}}
        pages = {(p["file_id"], p["page"]) for p in self.rows["pages"]}
        for row in security:
            if row["record_type"] == "page":
                self.assertIn((row["file_id"], row["page"]), pages)
            else:
                self.assertIn(row[keys[row["record_type"]]], known[row["record_type"]], row)
        for name, entry in manifest["files"].items():
            raw = (self.k1_sidecars / name).read_bytes()
            self.assertEqual(entry["sha256"], hashlib.sha256(raw).hexdigest(), name)
            if entry["format"] == "jsonl":
                self.assertEqual(entry["rows"], len(raw.decode("utf-8").splitlines()), name)
        [form_row] = [r for r in security if r["record_type"] == "form"]
        self.assertEqual(form_row["sensitivity"], "confidential_financial")
        cost_signals = [s for s in form_row["signals"] if s.get("rule_id") == "fin_cost_label"]
        self.assertTrue(cost_signals, form_row["signals"])
        self.assertTrue(any("Daily Cost" in (s.get("label") or "") for s in cost_signals), cost_signals)
        for name in ("security_metadata.jsonl", "provenance_caveats.jsonl"):
            raw = (self.k1_sidecars / name).read_bytes()
            self.assertNotIn(b"1,250", raw, name)
            parsed = read_jsonl(self.k1_sidecars / name)
            self.assertFalse([s for s in strings(parsed) if "1,250" in s or "1250" in s], name)

    def test_x8_release_bytes_unchanged_and_second_run_is_byte_equal(self):
        before = tree_hashes(self.release)
        out = self.root / "second-run"
        code, result = run_cli("sidecars", str(self.corpus.root), "--release", str(self.release), "--out", str(out))
        self.assertEqual((code, result["status"]), (0, "pass"))
        self.assertEqual(tree_hashes(self.release), before)
        self.assertEqual(summary(self.release)["status"], "pass")
        for name in ("security_metadata.jsonl", "provenance_caveats.jsonl", sidecars.MANIFEST_NAME):
            self.assertEqual((out / name).read_bytes(), (self.standalone / name).read_bytes(), name)

    def test_x8_consumer_rejects_a_tampered_file_and_another_release(self):
        tampered = self.root / "tampered"
        shutil.copytree(self.standalone, tampered)
        path = tampered / "security_metadata.jsonl"
        data = bytearray(path.read_bytes())
        data[10] = ord("X") if data[10] != ord("X") else ord("Y")
        path.write_bytes(bytes(data))
        ok, reason, _ = sidecars.verify_sidecars(self.release, tampered)
        self.assertFalse(ok)
        self.assertIn("sha256 differs", reason)
        self.assertIsNone(sidecars.load_verified_sidecars(self.release, tampered))
        other = self.root / "other-release"
        shutil.copytree(self.release, other)
        with (other / "SHA256SUMS").open("a", encoding="utf-8", newline="\n") as handle:
            handle.write("0" * 64 + "  extra.txt\n")
        ok, reason, _ = sidecars.verify_sidecars(other, self.standalone)
        self.assertFalse(ok)
        self.assertIn("another release", reason)

    def test_x8b_k1_path_and_standalone_path_give_the_same_rows(self):
        for name in ("security_metadata.jsonl", "provenance_caveats.jsonl"):
            self.assertEqual((self.k1_sidecars / name).read_bytes(), (self.standalone / name).read_bytes(), name)
        self.assertTrue((self.k1_sidecars / "template_decisions.json").is_file())
        standalone = json.loads((self.standalone / sidecars.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertNotIn("template_decisions.json", standalone["files"])
        self.assertFalse((self.standalone / "template_decisions.json").exists())
        self.assertEqual(standalone["inputs"]["export_findings"], "not_evaluated: standalone run")
        self.assertEqual(standalone["inputs"]["pdf_signals"], "evaluated")
        without = json.loads((self.no_corpus / sidecars.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertTrue(without["inputs"]["pdf_signals"].startswith("not_evaluated"), without["inputs"])

    def test_x9_interrupted_write_leaves_no_usable_set(self):
        out = self.root / "interrupted"
        shutil.copytree(self.standalone, out)
        self.assertTrue(sidecars.verify_sidecars(self.release, out)[0])
        real, calls = os.replace, []

        def failing(source, target, *args, **kwargs):
            calls.append(Path(target).name)
            if len(calls) == 2:
                raise OSError("simulated failure on the second data file")
            return real(source, target, *args, **kwargs)

        with patch.object(sidecars.os, "replace", side_effect=failing):
            with self.assertRaises(sidecars.SidecarError):
                sidecars.write_sidecars(self.release, out, corpus=None, path="standalone")
        self.assertEqual(len(calls), 2)
        self.assertNotIn(sidecars.MANIFEST_NAME, calls)
        self.assertFalse((out / sidecars.MANIFEST_NAME).exists())
        self.assertFalse([p for p in out.iterdir() if p.name.startswith(".sidecars-tmp-")])
        ok, reason, _ = sidecars.verify_sidecars(self.release, out)
        self.assertEqual((ok, reason), (False, "no sidecar manifest"))

    def test_x10_evaluator_uses_verified_sidecars_and_ignores_tampered_ones(self):
        from graph_builder.corpus.eval_gold import Release, load_caveats, uncertainty_routing
        release = Release(self.release, str(self.release))
        caveats, status = load_caveats(self.standalone, release)
        self.assertEqual(status, "VERIFIED: provenance caveats loaded")
        self.assertEqual(len(caveats["rows"]), len(read_jsonl(self.standalone / "provenance_caveats.jsonl")))
        config = json.loads((ROOT / "configs/benchmarks/track_a_eval_v1.json").read_text(encoding="utf-8"))
        routed = uncertainty_routing(release, config, caveats, status)
        self.assertNotEqual(routed["e1"].get("status"), "NOT MEASURED")
        self.assertIn("quality_review", routed["e1"])
        tampered = self.root / "tampered-for-evaluator"
        shutil.copytree(self.standalone, tampered)
        path = tampered / "provenance_caveats.jsonl"
        path.write_bytes(path.read_bytes() + b"\n{}\n")
        caveats, status = load_caveats(tampered, release)
        self.assertIsNone(caveats)
        self.assertEqual(status, "UNUSED: sidecar consumer check failed")
        self.assertEqual(uncertainty_routing(release, config, caveats, status)["e1"]["status"], "NOT MEASURED")


DEMO_V2 = ROOT / "data/interim/k1/demo-v2"
DEMO_V2_EVENTS = 161  # T/BASELINE.md and A-D15: the compat check on demo-v2 counts 161 NPT events


def real_release() -> tuple[Path | None, str]:
    named = os.environ.get("TRACK_A_K1_RELEASE")
    for candidate in ([Path(named)] if named else []) + [DEMO_V2]:
        if (candidate / "manifest.json").is_file():
            return candidate, ""
    return None, "set TRACK_A_K1_RELEASE or build data/interim/k1/demo-v2"


class MiniRealReleaseTests(unittest.TestCase):
    """T-X7: the checks that need the AK-3 daily reports and the NPT report of the real demo release."""

    @classmethod
    def setUpClass(cls):
        cls.release, reason = real_release()
        if cls.release is None:
            raise unittest.SkipTest(reason)
        cls.is_demo_v2 = cls.release.resolve() == DEMO_V2.resolve()
        cls.compat = load_module("track_a_cross_track_compat_real", ROOT / "scripts/check_k1_graphrag_compat.py")

    def test_x7_compat_daily_reports(self):
        if not self.is_demo_v2:
            self.skipTest("the daily-report check expects demo-v2 content (appx 30 p17 = 16 chunks); "
                          f"{self.release} is not data/interim/k1/demo-v2")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            daily = self.compat.check_daily_reports(self.release / "chunks.jsonl")
        self.assertTrue(daily, output.getvalue())

    def test_x7_compat_events(self):
        named = os.environ.get("TRACK_A_K1_EXPECT_EVENTS")
        if named:
            expected = int(named)
        elif self.is_demo_v2:
            expected = DEMO_V2_EVENTS
        else:
            self.skipTest(f"{DEMO_V2_EVENTS} events is a demo-v2 count; set TRACK_A_K1_EXPECT_EVENTS for {self.release}")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            events = self.compat.check_events(self.release / "chunks.jsonl", expected)
        self.assertTrue(events, output.getvalue())

    def test_x7_package_validator_passes(self):
        result = summary(self.release)
        self.assertEqual((result["status"], len(result["errors"])), ("pass", 0), result["errors"][:5])

    def test_x7_sidecar_consumer_check(self):
        qa = ROOT / "data/interim/qa" / self.release.name
        if not (qa / sidecars.MANIFEST_NAME).is_file():
            self.skipTest(f"no sidecar set at {qa.relative_to(ROOT).as_posix()}")
        ok, reason, _ = sidecars.verify_sidecars(self.release, qa)
        self.assertTrue(ok, reason)


if __name__ == "__main__":
    unittest.main()
