"""Trace local extraction failures, missed demo phrases and QA decisions to their inputs."""
from __future__ import annotations

from collections import defaultdict
from functools import cache
import gzip
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from docling_core.transforms.serializer.markdown import MarkdownDocSerializer
from docling_core.types.doc import ContentLayer, DoclingDocument

from graph_builder.corpus import eval_gold as ev, eval_metrics as em
from graph_builder.corpus.chunking import keep_pattern
from graph_builder.corpus.process import output_directory
from graph_builder.corpus.text_layer import source_document_cache, source_page
from graph_builder.ingestion.filters import dropped_item_reasons, filter_running_lines
from scripts import run_track_a_judge as judge
from scripts.build_track_a_eval_release import CatalogState
from scripts.run_track_a_ablation import SPEC, read_json, write_json
from scripts.run_track_a_component_ablation import OUT, evaluate
from scripts.run_track_a_parser_comparison import CACHED, LOCAL_RULES
from scripts.track_a_eval_workflow import allocate_cases, merge_judges

QA = ROOT / "data/interim/qa/demo-v3"
LOCAL_QA = ROOT / "data/interim/eval/local-non-demo/sidecars_v3"
DEMO = ROOT / "data/interim/ablation/demo-v3"


class Evidence:
    def __init__(self, spec: dict):
        self.raw = ROOT / spec["raw"]
        self.catalogs = {}
        for location in CACHED.values():
            state = CatalogState(ROOT / location, ROOT / spec["models"])
            self.catalogs.update({doc["sha256"]: (state, doc) for doc in state.corpus.documents()})

    @cache
    def docling(self, sha: str) -> tuple[DoclingDocument, DoclingDocument, dict, dict]:
        state, doc = self.catalogs[sha]
        folder = output_directory(state.corpus, doc["doc_id"], state.fingerprint)
        with gzip.open(folder / "docling.json.gz", "rt", encoding="utf-8") as stream:
            original = DoclingDocument.model_validate_json(stream.read())
        config = state.corpus.config["filters"]
        filtered, _ = filter_running_lines(original, config["margin_band"], config["frequency"],
                                           config["running_block_max_gap_lines"], config["running_block_alignment_lines"],
                                           config["running_line_fragment_gap_lines"], keep_pattern(config.get("keep_line_patterns", [])),
                                           config.get("running_line_position_tolerance"), config.get("running_line_min_pages"),
                                           config.get("running_line_keep_varying_numbers", False))
        serializer = MarkdownDocSerializer(doc=filtered)
        excluded = dropped_item_reasons(filtered, config.get("toc_leader_min_dots"),
                                        render_table=lambda item: serializer.serialize(item=item).text)
        return original, filtered, excluded, read_json(folder / "document.json")

    @cache
    def page(self, sha: str, number: int) -> dict:
        _, document = self.catalogs[sha]
        pdf = self.raw / document["original_name"]
        original, filtered, excluded, work = self.docling(sha)
        with source_document_cache(pdf):
            source = source_page(pdf, number)
            upright = source_page(pdf, number, upright=True)
        raw_words = upright["words"]
        docling = docling_page(original, number)
        retained = docling_page(filtered, number)
        return {"page": number, "pdf": document["original_name"], "native_rotation": source["rotation"],
                "upright_turn": upright["upright_turn"], "pdf_words": raw_words,
                "analysis": work["pages"][number - 1], "docling": docling, "after_running_line_filter": retained,
                "other_exclusions": {item["ref"]: excluded[item["ref"]] for item in retained if item["ref"] in excluded}}


def docling_page(document: DoclingDocument, page: int) -> list[dict]:
    output = []
    for item, _ in document.iterate_items(included_content_layers=set(ContentLayer), traverse_pictures=True):
        for provenance in getattr(item, "prov", []):
            if provenance.page_no != page:
                continue
            bbox = provenance.bbox.to_top_left_origin(document.pages[page].size.height)
            box = [bbox.l, bbox.t, bbox.r, bbox.b]
            row = {"ref": item.self_ref, "label": item.label.value, "bbox": box, "text": getattr(item, "text", "")}
            if item.label.value == "table":
                row["dimensions"] = [item.data.num_rows, item.data.num_cols]
                row["cells"] = [dict(row=cell.start_row_offset_idx, column=cell.start_col_offset_idx, text=cell.text)
                                for cell in item.data.table_cells]
            output.append(row)
    return output


def k1_page(release: ev.Release, fid: str, number: int) -> dict:
    return {"chunks": release.chunks_on.get((fid, number), []), "tables": release.tables_on.get((fid, number), []),
            "forms": release.forms_on.get((fid, number), []),
            "findings": [f for f in release.manifest.get("table_findings", {}).get(fid, []) if f.get("page") == number]}


def phrase_evidence(evidence: Evidence, release: ev.Release, manifest: dict, report: dict, configs: dict) -> list[dict]:
    rows = []
    for row in report["cases"]:
        if row["kind"] != "page_phrases" or row["status"] != "EVALUATED":
            continue
        ident = row["case_id"]
        sha = manifest["sources"][configs[ident]["source_key"]]["sha256"]
        fid = release.by_sha[sha]["file_id"]
        for item in row["metrics"]["missing"]:
            page, phrase = item["page"], item["phrase"]
            here = evidence.page(sha, page)
            target = em.norm_loose(phrase)
            words = here["pdf_words"]
            found = []
            for start, word in enumerate(words):
                if not target.startswith(em.norm_loose(word["text"])):
                    continue
                for length in range(1, min(2 * len(target.split()) + 2, len(words) - start) + 1):
                    span = words[start:start + length]
                    if em.norm_loose(" ".join(w["text"] for w in span)) == target:
                        found.append(span)
                        break
            k1 = k1_page(release, fid, page)
            rows.append({"case_id": ident, "phrase": phrase, "source": here["pdf"], "page": page,
                         "source_phrase_hits": found, "evidence": here, "k1": k1})
    return rows


def local_evidence(evidence: Evidence, release: ev.Release, gold: dict, report: dict, cases: dict) -> dict:
    rows, empty = [], []
    for row in report["cases"]:
        if row["status"] != "EVALUATED":
            continue
        entry = cases[row["case_id"]]
        sha = gold["sources"][entry["source_key"]]["sha256"]
        file = release.by_sha[sha]
        pages = []
        for number in entry["page_numbers"]:
            source = evidence.page(sha, number)
            final = k1_page(release, file["file_id"], number)
            if region := entry.get("bbox"):
                overlaps = []
                for table in final["tables"]:
                    box = ev.table_box(table, number)
                    if box:
                        overlaps.append({"table_id": table["table_id"], "bbox": box,
                                         "overlap": ev.overlap_over_smaller(region, box), "iou": ev.iou(region, box)})
                final["bbox_overlaps"] = overlaps
            pages.append({"source": source, "k1": final})
        rows.append({"case_id": row["case_id"], "gold_bbox": entry.get("bbox"), "doc_id": file["doc_id"],
                     "evaluation": row, "pages": pages})
    for section in report["completeness"].values():
        for row in section["empty_page_list"]:
            fid, number = row["file_id"], row["page"]
            file = next(file for file in release.files if file["file_id"] == fid)
            empty.append({"file_id": fid, "evidence": evidence.page(file["sha256"], number), "k1": k1_page(release, fid, number)})
    return {"cases": rows, "empty_pages": empty}


def alignment_diagnostics(local: dict, cases: dict) -> dict:
    """Probe the effect of row alignment using the reviewed header counts."""
    targets = {"dg-akutan-cement", "dg-akutan-mud"}
    results = {}
    for row in local["cases"]:
        ident, evaluated = row["case_id"], row["evaluation"]
        if ident not in targets:
            continue
        truth = cases[ident]["ground_truth"]
        table = next(t for t in row["pages"][0]["k1"]["tables"] if t["table_id"] == evaluated["matched"]["table_id"])
        scores = ev.jsonable(em.table_scores(truth, {"grid": table["grid"], "header_rows": truth["header_rows"]}))
        results[ident] = {"published_header_rows": table["header_rows"], "reviewed_header_rows": truth["header_rows"],
                          "published_numeric_exact": evaluated["metrics"]["numeric"]["exact"], "aligned_scores": scores}
    return results


def source_phrase_blocks(raw: Path, phrases: list[dict]) -> dict:
    """Keep the alternate reader's PDF text blocks for phrases split in PDFium order."""
    import pymupdf

    rows = []
    for row in phrases:
        if row["source_phrase_hits"]:
            continue
        with pymupdf.open(raw / row["source"]) as pdf:
            page = pdf[row["page"] - 1]
            blocks = [{"bbox": block[:4], "text": block[4]} for block in page.get_text("blocks", sort=True) if block[6] == 0]
        rows.append({"phrase": row["phrase"], "pymupdf_blocks": blocks})
    return {"phrases": rows}


def qa_cases(gold: dict, release: ev.Release, report: dict, verdicts: dict, cases: dict) -> dict:
    ledger, status = ev.load_ledger(QA / "qa-ledger.json", release)
    if ledger is None:
        raise ValueError(f"Demo QA ledger is unavailable: {status}")
    page_signals, table_signals = ev.ledger_index(ledger)
    caveats, caveat_status = ev.load_caveats(QA, release)
    by_case = {row["case_id"]: row for row in report["cases"]}
    severity = set(ev.load_config(None)["flag_severities"])
    rows = []
    heading = ("table_grid", "keyed_cells", "table_join")
    for ident, case in cases.items():
        if case["verification_status"] != "human_verified":
            continue
        row = by_case[ident]
        file = release.by_sha.get(gold["sources"][case["source_key"]]["sha256"])
        pages = case["page_numbers"]
        ids = row["matched"].get("table_ids") or [row["matched"].get("table_id")]
        on_pages = [signal for page in pages for signal in page_signals.get((file["file_id"], page), [])] if file else []
        eligible = row["status"] == "EVALUATED" and row["counted"] and file is not None
        scoped = [signal for tid in ids for signal in table_signals.get(tid, [])] if row["kind"] in heading else on_pages
        signals = sorted({signal["code"] for signal in scoped if signal["severity"] in severity})
        by_page = [chunk for page in pages for chunk in release.chunks_on.get((file["file_id"], page), [])] if file else []
        review_chunks = sorted({chunk["chunk_id"] for chunk in by_page if chunk.get("quality") == "review"})
        rows.append({"case_id": ident, "status": row["status"], "counted": row["counted"], "kind": row["kind"],
                     "defective": row["defective"], "quality_review": row["flagged_review"], "judge_eligible": eligible,
                     "judge_warn_codes": signals, "scoped_signals": scoped, "page_signals": on_pages,
                     "cross_reader": verdicts.get(ident), "demo_page_review_chunk_ids": review_chunks,
                     "caveats": [c for c in (caveats or {}).get("rows", [])
                                 if file and c.get("file_id") == file["file_id"] and (set(c.get("pages") or []) & set(pages)
                                                                                       or c.get("page") in pages)]})
    scoped = [row for row in rows if row["judge_eligible"]]
    codes = sorted({signal["code"] for doc in ledger["documents"]
                    for item in [doc, *doc["pages"], *doc["tables"]] for signal in item.get("signals", [])})
    matrix = {code: ev.jsonable(em.triage((row["defective"], code in row["judge_warn_codes"]) for row in scoped))
              for code in codes}
    qa = ev.jsonable(em.binary_calibration((row["defective"], bool(row["judge_warn_codes"])) for row in scoped))
    expected = next(j["result"] for j in report["judges"]
                    if j["judge"] == "qa_sidecar" and j["verification_status"] == "human_verified")
    if any(qa[key] != expected[key] for key in ("TP", "FP", "FN", "TN")):
        raise ValueError("Case-level QA reconstruction differs from the evaluator")
    return {"cases": rows, "by_warn_code": matrix, "caveat_status": caveat_status, "combined_qa": expected,
            "combined_quality_review": report["triage"]["human_verified"], "judges": report["judges"]}


def write_markdown(out: Path, phrases: list[dict], local: dict, qa: dict) -> None:
    lines = ["# Track A failure evidence", "", "## Local PDF cases", "",
             "| Case | Pages | Result | Exact numeric cells |", "|---|---|---|---:|"]
    for row in local["cases"]:
        case = row["evaluation"]
        pages = ", ".join(str(page["source"]["page"]) for page in row["pages"])
        counts = case["metrics"].get("numeric", {}).get("exact")
        score = f"{counts['numerator']}/{counts['denominator']}" if counts else "—"
        lines.append(f"| `{row['case_id']}` | {pages} | {'Defective' if case['defective'] else 'Pass'} | {score} |")
    lines += ["", "[Source glyphs, Docling items, K1 candidates and empty pages](local_evidence.json)", "",
              "## Missed page phrases", "", "| Case | Page | Phrase | Contiguous PDFium matches |", "|---|---:|---|---:|"]
    for row in phrases:
        phrase = row["phrase"].replace("|", "\\|")
        lines.append(f"| `{row['case_id']}` | {row['page']} | {phrase} | {len(row['source_phrase_hits'])} |")
    lines += ["", "[PDF word coordinates, filtered items and chunks](phrases.json)", "", "## QA signal calibration", "",
              "Rows apply one WARN code at a time over the eligible human cases. Codes may overlap.", "",
              "| Signal | TP | FP | FN | TN |", "|---|---:|---:|---:|---:|"]
    for name, counts in {"Any scoped WARN": qa["combined_qa"], **qa["by_warn_code"]}.items():
        summary = " | ".join(str(counts[key]) for key in ("TP", "FP", "FN", "TN"))
        lines.append(f"| {name} | {summary} |")
    lines += ["", "[Case decisions, signals and cross-reader verdicts](qa.json)"]
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    spec = read_json(SPEC)
    gold_path = ROOT / spec["gold"]
    gold = ev.load_gold(gold_path)
    cases = {case["case_id"]: case for case in gold["cases"]}
    out = OUT / "forensics"
    out.mkdir(parents=True, exist_ok=True)
    demo, local = [ev.Release(path, str(path)) for path in (DEMO, LOCAL_RULES)]
    shards = []
    for name, release, ids in zip(("demo", "local"), (demo, local), allocate_cases(gold, [demo, local])):
        path = out / f"cross_reader_{name}.json"
        parameters = [arg for ident in ids for arg in ("--case-id", ident)]
        if judge.main(["--backend", "cross_reader", "--gold", str(gold_path), "--release", str(release.path),
                       "--raw", spec["raw"], "--out", str(path), *parameters]):
            raise RuntimeError(f"Cross-reader failed for {name}")
        shards.append(path)
    merged = out / "cross_reader_combined.json"
    combined = merge_judges(shards, merged)
    qa_args = ("--qa-ledger", str(QA / "qa-ledger.json"), "--sidecars", str(QA))
    demo_report, _ = evaluate(spec, demo.path, out / "demo", additional=(*qa_args, "--judge", str(shards[0])))
    local_report, _ = evaluate(spec, local.path, out / "local", additional=("--sidecars", str(LOCAL_QA), "--judge", str(shards[1])))
    combined_report, _ = evaluate(spec, demo.path, out / "combined",
                                  additional=("--release", str(local.path), *qa_args, "--judge", str(merged)))
    evidence = Evidence(spec)
    phrases = phrase_evidence(evidence, demo, gold, demo_report, cases)
    write_json(out / "phrases.json", {"misses": phrases})
    write_json(out / "source_phrase_blocks.json", source_phrase_blocks(evidence.raw, phrases))
    local_data = local_evidence(evidence, local, gold, local_report, cases)
    write_json(out / "local_evidence.json", local_data)
    write_json(out / "alignment_diagnostics.json", alignment_diagnostics(local_data, cases))
    qa = qa_cases(gold, demo, combined_report, {row["case_id"]: row for row in combined["verdicts"]}, cases)
    qa["demo_judges"] = demo_report["judges"]
    qa["demo_quality_review"] = demo_report["triage"]["human_verified"]
    write_json(out / "qa.json", qa)
    write_markdown(out, phrases, local_data, qa)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
