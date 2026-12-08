"""WS6 provenance caveats sidecar (design 7.1 / 7.3, addendum R3-12 / R3-13 / B-1): one signal per tag, negatives,
inheritance, determinism, PDF rotation signals and the displayed -> upright transform."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from graph_builder.corpus import provenance_caveats as pc
from graph_builder.corpus import sidecars
from graph_builder.corpus.orientation import rotate_bbox
from graph_builder.corpus.text_layer import physical_box, source_page
from test_corpus_section_context import text_pdf

ROOT = Path(__file__).resolve().parents[1]
RULES = pc.load_rules()
FID = "f" + "3" * 16
NOTE_KINDS = [{"kind": "records_not_printed", "pattern": "^(\\d+) records? not printed$", "sample": "2 records not printed"}]
WORDS = "Daily drilling report operations summary depth casing cement mud weight"


def manifest(kinds=NOTE_KINDS, findings=None) -> dict:
    value = {"identity": "identity-pc", "schema_version": 1, "corpus_fingerprint": "cf", "table_findings": findings or {}}
    if kinds is not None:
        value["config"] = {"k1": {"table_rules": {"operations_summary": {"schema": {"annotation_kinds": kinds}}}}}
    return value


def page(number: int, mode: str = "text", attempts=None, width=600.0, height=800.0) -> dict:
    return {"file_id": FID, "page": number, "page_id": f"{FID}:p{number}", "mode": mode, "status": "ok",
            "rotation_attempts": attempts or [], "width": width, "height": height}


def chunk(cid: str, text: str = "Drilled ahead.", number: int = 1, regions=None, *, table_id=None, form_id=None,
          ocr=False, quality="ok", pages=None, kind="text") -> dict:
    return {"chunk_id": f"{FID}:{cid}", "file_id": FID, "page": number, "pages": pages or [number],
            "regions": regions if regions is not None else [], "parent_id": f"{FID}:s1",
            "table_id": table_id, "form_id": form_id, "text": text, "ocr": ocr, "quality": quality, "type": kind}


def table(tid: str, parts: list[dict], status: str = "single", reasons=None, header_rows: int = 1) -> dict:
    return {"table_id": f"{FID}:{tid}", "file_id": FID, "pages": sorted({p["page"] for p in parts}),
            "regions": [{"page": p["page"], "bbox": p["bbox"]} for p in parts], "parts": parts,
            "join": {"status": status, **({"reasons": reasons} if reasons is not None else {})},
            "header_rows": header_rows}


def part(number: int, bbox=(50, 100, 500, 300), header=(("A", "B"),), source_ref="#/tables/1", rows=(0, 5)) -> dict:
    return {"page": number, "bbox": list(bbox), "header": [list(h) for h in header], "source_ref": source_ref,
            "row_start": rows[0], "row_end": rows[1]}


def form(fid: str, number: int = 1, rotation: int = 0, text_layer_only: bool = True) -> dict:
    return {"form_id": f"{FID}:{fid}", "file_id": FID, "page": number, "rotation": rotation,
            "text_layer_only": text_layer_only, "fields": []}


def release(pages=None, tables=None, forms=None, chunks=None, **manifest_args) -> dict:
    return {"manifest": manifest(**manifest_args), "files": [{"file_id": FID, "sha256": "a" * 64}],
            "pages": pages or [page(1)], "parents": [], "tables": tables or [], "forms": forms or [],
            "chunks": chunks or []}


def caveats(rows, record_id: str, tag: str | None = None) -> list[dict]:
    found = [c for r in rows if r["record_id"] == f"{FID}:{record_id}" for c in r["caveats"]]
    return [c for c in found if tag is None or c["tag"] == tag]


class RulesTests(unittest.TestCase):
    def test_default_rules_load_and_cover_all_eight_tags(self):
        self.assertEqual(set(RULES["codes"]), set(pc.TAGS))
        self.assertEqual(len(pc.TAGS), 8)

    def test_invalid_rules_are_rejected(self):
        for change in (lambda r: r.pop("codes"), lambda r: r["codes"].pop("rotated_source"),
                       lambda r: r["rotation"].update(angles=[45]), lambda r: r.update(schema_version="x/9"),
                       lambda r: r["rotation"].update(table_finding_min_overlap=0)):
            broken = copy.deepcopy(RULES)
            change(broken)
            with self.assertRaises(ValueError):
                pc.validate_rules(broken)

    def test_rule_code_names_no_document(self):
        source = (ROOT / "src/graph_builder/corpus/provenance_caveats.py").read_text(encoding="utf-8").lower()
        config = (ROOT / "configs/corpus/provenance_caveats.json").read_text(encoding="utf-8").lower()
        for needle in ("gdr", "ak-3", "ak3", "appx", "68-32", "56-32", "forge"):
            self.assertNotIn(needle, source)
            self.assertNotIn(needle, config)


class TruncationTests(unittest.TestCase):
    def build(self, text: str, regions=None, tables=None, **kwargs):
        regions = regions if regions is not None else [{"page": 1, "bbox": [40, 470, 115, 480]}]
        return pc.caveats_for_release(release(chunks=[chunk("s1:c0", text, regions=regions)], tables=tables, **kwargs), RULES)

    def test_anchored_line_matches_and_picks_the_nearest_table_below(self):
        tables = [table("t1", [part(1, bbox=(40, 482, 500, 600))]), table("t2", [part(1, bbox=(40, 520, 500, 700))]),
                  table("t0", [part(1, bbox=(40, 100, 500, 300))])]
        rows = self.build("Bit data\n6 records not printed", tables=tables)
        [note] = caveats(rows, "s1:c0", "truncated_source_print")
        self.assertEqual(note["code"], "ANNOTATION_RECORDS_NOT_PRINTED")
        self.assertEqual((note["evidence"]["count"], note["evidence"]["match"], note["evidence"]["table_id"]),
                         (6, "geometric_below_same_page", f"{FID}:t1"))
        [linked] = caveats(rows, "t1", "truncated_source_print")
        self.assertEqual(linked["evidence"]["note_chunk_id"], f"{FID}:s1:c0")
        self.assertEqual(caveats(rows, "t2") + caveats(rows, "t0"), [])

    def test_sentence_containing_the_phrase_does_not_match(self):
        for text in ("2 records not printed yet", "The report says 2 records not printed", "9 records not printed Mud Reports"):
            self.assertEqual(self.build(text), [], text)

    def test_case_insensitive_singular(self):
        rows = self.build("1 Record not printed")
        self.assertEqual(caveats(rows, "s1:c0")[0]["evidence"]["count"], 1)

    def test_no_table_within_the_gap_gives_match_none(self):
        rows = self.build("6 records not printed", tables=[table("t1", [part(1, bbox=(40, 600, 500, 700))])])
        [note] = caveats(rows, "s1:c0")
        self.assertEqual((note["evidence"]["match"], note["evidence"]["match_reason"]), ("none", "no_table_below_within_gap"))
        self.assertEqual(caveats(rows, "t1"), [])

    def test_note_not_on_the_last_line_or_several_regions_is_not_matched(self):
        tables = [table("t1", [part(1, bbox=(40, 482, 500, 600))])]
        rows = self.build("6 records not printed\nmore text", tables=tables)
        self.assertEqual(caveats(rows, "s1:c0")[0]["evidence"]["match_reason"], "note_not_last_line")
        two = [{"page": 1, "bbox": [40, 470, 115, 480]}, {"page": 1, "bbox": [40, 300, 115, 310]}]
        rows = self.build("6 records not printed", regions=two, tables=tables)
        self.assertEqual(caveats(rows, "s1:c0")[0]["evidence"]["match_reason"], "note_region_ambiguous")

    def test_equal_gap_tie_is_not_matched(self):
        tables = [table("t1", [part(1, bbox=(40, 482, 200, 600))]), table("t2", [part(1, bbox=(300, 482, 500, 600))])]
        rows = self.build("6 records not printed", tables=tables)
        self.assertEqual(caveats(rows, "s1:c0")[0]["evidence"]["match_reason"], "tie")

    def test_fallback_to_the_qa_annotation_patterns(self):
        rows = self.build("6 records not printed", kinds=None)
        self.assertEqual(caveats(rows, "s1:c0")[0]["evidence"]["kind"], "records_not_printed")
        self.assertEqual(self.build("see 6 records not printed below", kinds=None), [])  # still a whole-line match


class OcrTests(unittest.TestCase):
    def test_hybrid_page_flags_the_docling_table_but_not_the_text_layer_form(self):
        rows = pc.caveats_for_release(release(
            pages=[page(1, "hybrid")], tables=[table("t1", [part(1)])], forms=[form("f1")],
            chunks=[chunk("t1:c0", table_id=f"{FID}:t1", kind="table"), chunk("f1:c0", form_id=f"{FID}:f1", kind="form")]),
            RULES)
        self.assertEqual([c["evidence"] for c in caveats(rows, "t1", "ocr_unverified")],
                         [{"page": 1, "mode": "hybrid", "chunk_ocr": None}])
        self.assertEqual(len(caveats(rows, "t1:c0", "ocr_unverified")), 1)
        self.assertEqual(caveats(rows, "f1") + caveats(rows, "f1:c0"), [])

    def test_text_layer_table_part_is_exempt_and_mixed_table_is_partial(self):
        parts = [part(1, source_ref="textlayer:p1:0"), part(2, source_ref="#/tables/4", rows=(5, 9))]
        rows = pc.caveats_for_release(release(pages=[page(1, "hybrid"), page(2, "hybrid")],
                                              tables=[table("t1", parts, status="joined", reasons=["x"])]), RULES)
        [only] = caveats(rows, "t1", "ocr_unverified")
        self.assertEqual((only["evidence"]["page"], only["scope"]), (2, "partial"))
        rows = pc.caveats_for_release(release(pages=[page(1, "hybrid")],
                                              tables=[table("t1", [part(1, source_ref="textlayer:p1:0")])]), RULES)
        self.assertEqual(rows, [])

    def test_chunk_ocr_flag_counts_on_a_text_page_and_non_text_layer_form(self):
        rows = pc.caveats_for_release(release(pages=[page(1, "text"), page(2, "ocr")],
                                              forms=[form("f2", number=2, text_layer_only=False)],
                                              chunks=[chunk("s1:c0", ocr=True)]), RULES)
        self.assertEqual(caveats(rows, "s1:c0")[0]["evidence"], {"page": 1, "mode": "text", "chunk_ocr": True})
        self.assertEqual(caveats(rows, "f2")[0]["evidence"]["mode"], "ocr")

    def test_text_page_without_ocr_has_no_caveat(self):
        self.assertEqual(pc.caveats_for_release(release(chunks=[chunk("s1:c0")], tables=[table("t1", [part(1)])]), RULES), [])


class QualityAndJoinTests(unittest.TestCase):
    def test_review_chunk_and_inheritance_to_table_partial_or_record(self):
        chunks = [chunk("t1:c0", table_id=f"{FID}:t1", quality="review", kind="table"),
                  chunk("t1:c1", table_id=f"{FID}:t1", kind="table"),
                  chunk("f1:c0", form_id=f"{FID}:f1", quality="review", kind="form")]
        rows = pc.caveats_for_release(release(tables=[table("t1", [part(1)])], forms=[form("f1")], chunks=chunks), RULES)
        self.assertEqual(caveats(rows, "t1")[0]["scope"], "partial")
        self.assertEqual(caveats(rows, "t1")[0]["evidence"], {"quality": "review", "review_chunks": 1, "chunks": 2})
        self.assertEqual(caveats(rows, "f1")[0]["scope"], "record")
        self.assertEqual(caveats(rows, "t1:c1"), [])
        self.assertEqual(caveats(rows, "t1:c0")[0]["tag"], "quality_review")

    def joined(self, second_header):
        parts = [part(1, rows=(0, 5)), part(2, header=second_header, rows=(5, 9))]
        chunks = [chunk("t1:c0", number=1, table_id=f"{FID}:t1", kind="table"),
                  chunk("t1:c1", number=2, table_id=f"{FID}:t1", kind="table")]
        return pc.caveats_for_release(release(pages=[page(1), page(2)], chunks=chunks,
                                              tables=[table("t1", parts, status="joined", reasons=["b", "a"])]), RULES)

    def test_joined_table_with_empty_header_part_carries_the_header(self):
        rows = self.joined(())
        [stitch] = caveats(rows, "t1", "multipage_stitch")
        self.assertEqual(stitch["evidence"]["page_span"], [1, 2])
        self.assertEqual(stitch["evidence"]["join_reasons"], ["a", "b"])
        self.assertEqual(len(caveats(rows, "t1:c0", "multipage_stitch")), 1)
        self.assertEqual(caveats(rows, "t1:c0", "header_carried"), [])
        self.assertEqual(caveats(rows, "t1:c1", "header_carried")[0]["evidence"], {"header_from_page": 1, "part_page": 2})

    def test_joined_table_with_repeated_header_has_no_header_carried(self):
        rows = self.joined((("A", "B"),))
        self.assertEqual([c for r in rows for c in r["caveats"] if c["tag"] == "header_carried"], [])
        self.assertTrue(caveats(rows, "t1", "multipage_stitch"))

    def test_uncertain_join_gives_join_uncertain_only(self):
        rows = pc.caveats_for_release(release(tables=[table("t1", [part(1)], status="uncertain", reasons=["r"])],
                                              chunks=[chunk("t1:c0", table_id=f"{FID}:t1", kind="table")]), RULES)
        self.assertEqual({c["tag"] for r in rows for c in r["caveats"]}, {"join_uncertain"})
        self.assertEqual(len(rows), 2)


class RotationTests(unittest.TestCase):
    def test_each_origin_separately(self):
        base = dict(tables=[table("t1", [part(1)])], chunks=[chunk("s1:c0")])
        rows = pc.caveats_for_release(release(pages=[page(1, attempts=[{"angle": 90}])], **base), RULES)
        self.assertEqual(caveats(rows, "t1")[0]["evidence"]["origins"], ["page_normalized"])
        self.assertEqual(caveats(rows, "s1:c0")[0]["evidence"]["to_upright"], None)  # turn unknown

        rows = pc.caveats_for_release(release(forms=[form("f1", rotation=270)],
                                              chunks=[chunk("f1:c0", form_id=f"{FID}:f1", kind="form")]), RULES)
        self.assertEqual(caveats(rows, "f1")[0]["evidence"]["origins"], ["form"])
        self.assertEqual(caveats(rows, "f1:c0")[0]["evidence"]["record_rotation"], 270)
        self.assertEqual(pc.caveats_for_release(release(forms=[form("f1", rotation=0)]), RULES), [])

        finding = {FID: [{"page": 1, "bbox": [52, 102, 498, 298], "rotation": [0, 270], "rule": "complex_grid"},
                         {"page": 1, "bbox": [52, 102, 498, 298], "rotation": [0, 0], "rule": "complex_grid"}]}
        rows = pc.caveats_for_release(release(findings=finding, **base), RULES)
        self.assertEqual([(r["record_id"], r["caveats"][0]["evidence"]["origins"]) for r in rows],
                         [(f"{FID}:t1", ["table_rule"])])
        far = {FID: [{"page": 1, "bbox": [400, 250, 700, 700], "rotation": [0, 270], "rule": "complex_grid"}]}
        self.assertEqual(pc.caveats_for_release(release(findings=far, **base), RULES), [])  # overlap < 0.9

        signals = {(FID, 1): {"pdf_rotate": 270, "upright_turn": 90}}
        rows = pc.caveats_for_release(release(pages=[page(1, width=800.0, height=600.0)], **base), RULES, signals)
        evidence = caveats(rows, "t1")[0]["evidence"]
        self.assertEqual((evidence["origins"], evidence["pdf_rotate"], evidence["upright_turn"]), (["pdf"], 270, 90))
        self.assertEqual(evidence["to_upright"], {"function": "graph_builder.corpus.orientation.rotate_bbox", "angle": 90,
                                                  "displayed_width": 800.0, "displayed_height": 600.0})

    def test_compensated_or_unknown_turn_gives_no_pdf_caveat(self):
        base = dict(tables=[table("t1", [part(1)])], chunks=[chunk("s1:c0")])
        for signal in ({"pdf_rotate": 90, "upright_turn": 0}, {"pdf_rotate": 270, "upright_turn": None}):
            self.assertEqual(pc.caveats_for_release(release(**base), RULES, {(FID, 1): signal}), [], signal)

    def test_pdf_signals_from_real_pages_plain_and_compensated(self):
        with tempfile.TemporaryDirectory() as tmp:
            lines = [(50, 750 - 20 * i, f"{WORDS} line {i}") for i in range(20)]
            plain = text_pdf(Path(tmp) / "plain.pdf", [lines, lines], rotate=270)
            data = release(pages=[page(1), page(2, "ocr")])
            signals, status = pc.pdf_signals_for_release(data, lambda fid: (plain, "evaluated"), RULES)
            self.assertEqual(status, {FID: "evaluated"})
            self.assertEqual(signals[(FID, 1)], {"pdf_rotate": 270, "upright_turn": 90})
            self.assertEqual(signals[(FID, 2)], {"pdf_rotate": 270, "upright_turn": None})  # OCR page: no text layer read
            compensated = compensated_pdf(Path(tmp) / "comp.pdf")
            signals, _ = pc.pdf_signals_for_release(release(), lambda fid: (compensated, "evaluated"), RULES)
            self.assertEqual(signals[(FID, 1)], {"pdf_rotate": 90, "upright_turn": 0})
            self.assertEqual(pc.caveats_for_release(release(chunks=[chunk("s1:c0")]), RULES, signals), [])

    def test_transform_round_trip_against_physical_box(self):
        with tempfile.TemporaryDirectory() as tmp:
            lines = [(50, 750 - 20 * i, f"{WORDS} line {i}") for i in range(20)]
            for rotate in (90, 180, 270):
                pdf = text_pdf(Path(tmp) / f"r{rotate}.pdf", [lines], rotate=rotate)
                layer = source_page(pdf, 1, upright=True)
                turn = layer["upright_turn"]
                self.assertEqual(turn, (-rotate) % 360)
                displayed_w, displayed_h = (layer["height"], layer["width"]) if turn in (90, 270) else (layer["width"], layer["height"])
                for word in layer["words"][:5]:
                    upright = [round(v, 6) for v in word["bbox"]]
                    displayed = physical_box(word["bbox"], layer)
                    back = rotate_bbox(displayed, displayed_w, displayed_h, turn)
                    self.assertEqual([round(v, 6) for v in back], upright, rotate)

    def test_reader_error_is_recorded_not_raised(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.pdf"
            bad.write_bytes(b"not a pdf")
            signals, status = pc.pdf_signals_for_release(release(), lambda fid: (bad, "evaluated"), RULES)
        self.assertEqual(signals, {})
        self.assertTrue(status[FID].startswith("not_evaluated: reader_error"))


def compensated_pdf(path: Path) -> Path:
    """/Rotate 90 page whose text is drawn turned, so the displayed page reads upright (upright_turn 0)."""
    content = "".join(f"BT /F1 12 Tf 0 1 -1 0 {50 + 20 * i} 50 Tm ({WORDS} line {i}) Tj ET\n" for i in range(20)).encode()
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [5 0 R] /Count 1 >>",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
               b"<< /Length %d >>\nstream\n" % len(content) + content + b"endstream",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Rotate 90 /Resources << /Font << /F1 3 0 R >> >> "
               b"/Contents 4 0 R >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for index, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + body + b"\nendobj\n"
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
    path.write_bytes(bytes(out))
    return path


class RowsAndDeterminismTests(unittest.TestCase):
    def sample(self) -> dict:
        return release(pages=[page(1, "hybrid"), page(2)],
                       tables=[table("t1", [part(1), part(2, header=(), rows=(5, 9))], status="joined", reasons=["x"])],
                       forms=[form("f1", rotation=270)],
                       chunks=[chunk("s1:c0", "6 records not printed", regions=[{"page": 1, "bbox": [40, 80, 115, 98]}]),
                               chunk("s2:c0", number=2),
                               chunk("t1:c0", table_id=f"{FID}:t1", quality="review", kind="table", pages=[1, 2])])

    def test_rows_only_for_records_with_a_caveat_in_release_order(self):
        rows = pc.caveats_for_release(self.sample(), RULES)
        self.assertEqual([(r["record_type"], r["record_id"]) for r in rows],
                         [("table", f"{FID}:t1"), ("form", f"{FID}:f1"), ("chunk", f"{FID}:s1:c0"), ("chunk", f"{FID}:t1:c0")])
        self.assertNotIn(f"{FID}:s2:c0", [r["record_id"] for r in rows])
        for row in rows:
            self.assertTrue(row["caveats"])
            self.assertEqual(row["caveats"], sorted(row["caveats"], key=pc._key))
            self.assertEqual(row["schema_version"], "k1-provenance-caveats/1")
        [form_row] = [r for r in rows if r["record_type"] == "form"]
        self.assertEqual((form_row["page"], form_row["chunk_id"], form_row["table_id"]), (1, None, None))

    def test_determinism_and_input_not_mutated(self):
        data = self.sample()
        before = json.dumps(data, sort_keys=True)
        first = pc.caveats_for_release(data, RULES)
        second = pc.caveats_for_release(copy.deepcopy(data), RULES)
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))
        self.assertEqual(json.dumps(data, sort_keys=True), before)

    def test_rows_validate_against_the_schema(self):
        import jsonschema
        schema = json.loads((ROOT / "configs/corpus/sidecar_schemas/provenance_caveats.schema.json").read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator.check_schema(schema)
        validator = jsonschema.Draft202012Validator(schema)
        signals = {(FID, 1): {"pdf_rotate": 270, "upright_turn": 90}}
        rows = pc.caveats_for_release(self.sample(), RULES, signals)
        tags = {c["tag"] for r in rows for c in r["caveats"]}
        self.assertEqual(tags, {"truncated_source_print", "ocr_unverified", "quality_review", "multipage_stitch",
                                "header_carried", "rotated_source"})
        for row in rows:
            self.assertEqual(list(validator.iter_errors(row)), [], row["record_id"])
        broken = copy.deepcopy(rows[0])
        broken["caveats"][0]["evidence"]["surprise"] = 1
        self.assertTrue(list(validator.iter_errors(broken)))


def write_release(folder: Path, data: dict, pdf_sha256: str) -> Path:
    folder.mkdir(parents=True)
    data = copy.deepcopy(data)
    data["files"] = [{"file_id": FID, "sha256": pdf_sha256, "doc_id": "d", "page_count": len(data["pages"])}]
    for name in sidecars.GROUPS:
        (folder / f"{name}.jsonl").write_text("".join(sidecars.dumps_row(r) for r in data[name]), encoding="utf-8",
                                              newline="\n")
    (folder / "manifest.json").write_text(json.dumps(data["manifest"]), encoding="utf-8")
    names = sorted(p.name for p in folder.iterdir() if p.is_file())
    (folder / "SHA256SUMS").write_text("".join(f"{hashlib.sha256((folder / n).read_bytes()).hexdigest()}  {n}\n"
                                               for n in names), encoding="utf-8", newline="\n")
    return folder


class FakeCorpus:
    def __init__(self, blob: Path):
        self.path = blob

    def blob(self, sha256: str) -> Path:
        return self.path


class EmitterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="caveats-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        lines = [(50, 750 - 20 * i, f"{WORDS} line {i}") for i in range(20)]
        self.pdf = text_pdf(self.tmp / "src.pdf", [lines], rotate=270)
        self.sha = hashlib.sha256(self.pdf.read_bytes()).hexdigest()
        data = release(pages=[page(1, width=800.0, height=600.0)], chunks=[chunk("s1:c0")])
        self.release = write_release(self.tmp / "releases" / "20261201T000000Z-bbbbbbbbbbbb", data, self.sha)
        emitters = self.tmp / "emitters"
        emitters.mkdir()
        shutil.copy(ROOT / "configs/corpus/sidecar_emitters/provenance_caveats.json", emitters / "provenance_caveats.json")
        self.config = emitters / "sidecars.json.cfg"
        self.config.write_text(json.dumps({"schema_version": "sidecars-config/1", "emitters_dir": str(emitters),
                                           "required_emitters": ["provenance_caveats"],
                                           "manifest_schema": "configs/corpus/sidecar_schemas/sidecars_manifest.schema.json"}),
                               encoding="utf-8")

    def rows(self, out: Path) -> list[dict]:
        ok, reason, _ = sidecars.verify_sidecars(self.release, out)
        self.assertTrue(ok, reason)
        return [json.loads(l) for l in (out / "provenance_caveats.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_registered_emitter_reads_pdf_signals_and_is_deterministic(self):
        out = self.tmp / "qa" / "a"
        result = sidecars.write_sidecars(self.release, out, config=self.config, corpus=FakeCorpus(self.pdf))
        self.assertEqual(result["inputs"]["pdf_signals"], "evaluated")
        rows = self.rows(out)
        self.assertEqual([c["tag"] for r in rows for c in r["caveats"]], ["rotated_source"])
        manifest = json.loads((out / sidecars.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(manifest["files"]["provenance_caveats.jsonl"]["inputs"]["pdf_signals_files"], {FID: "evaluated"})
        again = self.tmp / "qa" / "b"
        sidecars.write_sidecars(self.release, again, config=self.config, corpus=FakeCorpus(self.pdf), export_findings={},
                                path="k1")
        self.assertEqual((again / "provenance_caveats.jsonl").read_bytes(), (out / "provenance_caveats.jsonl").read_bytes())

    def test_sha256_mismatch_and_no_corpus_give_not_evaluated_and_no_pdf_caveat(self):
        tampered = self.tmp / "tampered.pdf"
        tampered.write_bytes(self.pdf.read_bytes() + b"\n%tamper\n")
        for label, corpus, expected in (("mismatch", FakeCorpus(tampered), f"not_evaluated: source sha256 mismatch {FID}"),
                                        ("none", None, "not_evaluated: no corpus")):
            out = self.tmp / "qa" / label
            result = sidecars.write_sidecars(self.release, out, config=self.config, corpus=corpus)
            self.assertEqual(result["inputs"]["pdf_signals"], expected, label)
            self.assertEqual(self.rows(out), [], label)
            manifest = json.loads((out / sidecars.MANIFEST_NAME).read_text(encoding="utf-8"))
            self.assertEqual(manifest["files"]["provenance_caveats.jsonl"]["inputs"]["pdf_signals"], expected, label)


if __name__ == "__main__":
    unittest.main()
