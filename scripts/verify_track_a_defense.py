"""Check the E63 evidence links, follow-up tables, protected files and Python scripts."""
from __future__ import annotations

import py_compile
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from graph_builder.corpus.store import file_sha256
from scripts.run_track_a_ablation import read_json, write_json
from scripts.run_track_a_component_ablation import OUT

DOCUMENT = ROOT / "docs/tracks/A-ingestion/ARCHITECTURE_EVIDENCE_AND_DEFENSE.md"
LABELS = {"c0_raw_docling": "C0", "c4_demo_v2": "C4", "demo_v3": "Demo-v3"}
OCR_LABELS = {"rapidocr": "RapidOCR", "easyocr": "EasyOCR", "tesseract": "Tesseract", "vietocr": "VietOCR"}


def ratio(pair) -> str:
    return "/".join(map(str, pair))


def followup_tables() -> dict[str, tuple[list[str], list[list]]]:
    ocr = read_json(OUT / "ocr/summary.json")
    local = read_json(OUT / "components_local/summary.json")
    downstream = read_json(OUT / "downstream/expanded_summary.json")
    tables = {}
    rows = []
    for name, result in ocr["engines"].items():
        if result["status"]["exit_code"]:
            continue
        groups = result["groups"]
        hybrid, scans, control = [groups[group] for group in ("hybrid", "new_dev_scan", "human_verified_control")]
        rows.append([OCR_LABELS[name], ratio([hybrid["numeric_matched"], hybrid["numeric_reference"]]),
                     ratio([hybrid["keyword_matched"], hybrid["keyword_reference"]]),
                     ratio([control["gold_numeric"]["shared"], control["gold_numeric"]["first"]]),
                     f"{hybrid['seconds_per_page']:.2f}", f"{scans['seconds_per_page']:.2f}",
                     f"{max(group['peak_rss_bytes'] for group in groups.values()) / 2**20:.1f}"])
    tables["OCR engines"] = (["Engine", "Hybrid native numeric tokens", "Hybrid native keywords", "Reviewed grid numeric tokens",
                              "Hybrid s/page", "Scan s/page", "Peak sampled RSS MiB"], rows)
    rows = []
    for name in OCR_LABELS:
        matches = [row for row in ocr["scan_scale_stability"] if row["engine"] == name]
        if not matches:
            continue
        shared, first, second = [sum(row[key] for row in matches) for key in ("shared", "first", "second")]
        union = first + second - shared
        rows.append([OCR_LABELS[name], shared, first, second, f"{shared / union:.4f}" if union else "undefined"])
    tables["OCR scale stability"] = (["Engine", "Shared numeric tokens", "180 dpi tokens", "216 dpi tokens", "Numeric multiset Jaccard"], rows)
    rows = []
    for run in local["runs"]:
        counts = run["counts"]
        rows.append([run["id"], ratio(run["metrics"]["numeric_exact"]), ratio(run["metrics"]["all_grid_row_drop"]),
                     *[counts[key] for key in ("tables", "forms", "chunks", "parents")],
                     "/".join("equal" if run["same_record_sha256"][key] else "different" for key in ("tables", "forms", "chunks", "parents"))])
    tables["Local component ablation"] = (["Local profile", "Numeric exact", "Rows dropped", "Tables", "Forms", "Chunks", "Parents",
                                           "Tables / forms / chunks / parents SHA-256"], rows)
    daily, events, cross, dates = [], [], [], []
    for name, label in LABELS.items():
        result = downstream["profiles"][name]
        for dataset, title in (("ak3_daily_v0", "Daily"), ("ak3_daily_heldout_v0", "Daily held-out")):
            plain = result["daily"][dataset]["bm25"]["metrics"]
            routed = result["daily"][dataset]["date_router_bm25"]["metrics"]
            daily.append([label, title, ratio(plain["hit_at_5"]), ratio(routed["hit_at_5"]),
                          ratio(routed["fact_hits"]), ratio(routed["gold_pages_recalled"]), ratio(plain["metadata_date_gold_available"])])
        for dataset, title in (("ak3_events_v0", "Events"), ("ak3_events_heldout_v0", "Events held-out")):
            metrics = result["events"][dataset]["metrics"]
            events.append([label, title, *[ratio(metrics[key]) for key in (
                "gold_answer_strict", "exact_event_selection", "matched_reference_rows", "grounded_rows", "row_supported_selected_rows")]])
        plain, perwell = [result["cross_report"][method]["metrics"] for method in ("bm25", "per_well_bm25")]
        cross.append([label, ratio(plain["mapped_chunk_hit_at_5"]), ratio(plain["hit_at_5"]), ratio(perwell["hit_at_5"]),
                      ratio(perwell["fact_hits"]), ratio(perwell["source_documents_recalled"]), ratio(perwell["all_facts_at_5"])])
    for name, label in {**LABELS, "no_section_context": "Demo-v3 without section context"}.items():
        result = downstream["profiles"][name]["daily"]
        inventory = result["date_inventory"]
        dates.append([label, inventory["metadata_chunks"], inventory["metadata_pages"], inventory["track_b_inferred_pages"],
                      inventory["legacy_metadata_disagreements"] if inventory["metadata_pages"] else "n/a",
                      *[ratio(result[dataset]["metadata_date_bm25"]["metrics"]["hit_at_5"]) for dataset in
                        ("ak3_daily_v0", "ak3_daily_heldout_v0")]])
    tables["Daily retrieval"] = (["Release", "Question set", "BM25 hit@5", "Date-routed hit@5", "Routed fact-page recall",
                                   "Routed source-page recall", "Metadata date has gold chunks"], daily)
    tables["Event replay"] = (["Release", "Question set", "Strict gold answers", "Exact event selection", "Gold event rows matched",
                                "Selected rows with valid chunk IDs", "Selected rows with cited table-row support"], events)
    tables["Cross-report retrieval"] = (["Release", "BM25 mapped-chunk hit@5", "BM25 page hit@5", "Per-well page hit@5",
                                         "Per-well fact-page recall", "Per-well document recall", "Per-well all-fact hit@5"], cross)
    tables["Date integration diagnostic"] = (["Release", "Metadata chunks", "Metadata pages", "Legacy inferred pages",
                                              "Legacy dates missing or disagreeing", "Metadata-route daily hit@5",
                                              "Metadata-route held-out hit@5"], dates)
    return tables


def render_tables(tables: dict) -> str:
    lines = []
    for name, (header, rows) in tables.items():
        lines += [f"## {name}", "", "| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
        lines += ["| " + " | ".join(map(str, row)) + " |" for row in rows]
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    required = {"PYTHONPATH": "src", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    if any(os.environ.get(key) != value for key, value in required.items()):
        raise ValueError("The defense verifier requires the registered Python environment variables")
    tables = followup_tables()
    (OUT / "followup_tables.md").write_text(render_tables(tables), encoding="utf-8")
    def normalize(text):
        return str(text).replace("−", "-").replace(",", "").replace("`", "").replace("**", "")
    text = DOCUMENT.read_text(encoding="utf-8")
    actual = {tuple(normalize(part.strip()) for part in line.strip("|").split("|"))
              for line in text.splitlines() if line.startswith("|")}
    for name, (_, rows) in tables.items():
        for row in rows:
            if tuple(map(normalize, row)) not in actual:
                raise ValueError(f"Measured table differs in {name}: {row}")
    protected = ["src/", "configs/corpus/k1.json", "configs/corpus/candidates/k1_demo_v3.json",
                 "configs/benchmarks/track_a_gold_v1.json", "configs/benchmarks/track_a_gates_v1.json",
                 "configs/benchmarks/track_a_eval_v1.json"]
    diff = subprocess.run(["git", "diff", "HEAD", "--exit-code", "--", *protected], cwd=ROOT, capture_output=True, check=True)
    if diff.stdout:
        raise ValueError("Protected production paths have changes")
    subprocess.run(["git", "diff", "--check"], cwd=ROOT, check=True)
    command = [sys.executable, "-m", "unittest", "tests.test_options_default_off", "tests.test_track_a_acceptance_gates"]
    tested = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    (OUT / "followup_unittest.txt").write_text(tested.stdout + tested.stderr, encoding="utf-8")
    if tested.returncode:
        raise RuntimeError("Requested tests failed")
    compiled = []
    for path in sorted((ROOT / "scripts").rglob("*.py")):
        target = OUT / "py_compile" / path.relative_to(ROOT / "scripts").with_suffix(".pyc")
        target.parent.mkdir(parents=True, exist_ok=True)
        py_compile.compile(str(path), cfile=str(target), doraise=True)
        compiled.append(str(path.relative_to(ROOT)))
    docs = [DOCUMENT, ROOT / "docs/experiments/E63-track-a-architecture-defense.md", ROOT / "docs/tracks/A-ingestion/README.md"]
    links = []
    for doc in docs:
        for target in re.findall(r"\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
            if target.startswith(("https://", "http://", "#")):
                continue
            if not (doc.parent / target.split("#")[0]).exists():
                raise ValueError(f"Missing link in {doc}: {target}")
            links.append([str(doc.relative_to(ROOT)), target])
    ocr = read_json(OUT / "ocr/summary.json")
    sample = read_json(OUT / "ocr/sample.json")
    sources = sorted({item["source"] for item in sample["samples"]})
    if any(not (path.startswith("data/raw/") or path == "data/interim/dataset-candidates/osti_rrge-3_completion.pdf") for path in sources):
        raise ValueError("OCR sample has an unauthorized source")
    for item in sample["samples"]:
        if file_sha256(ROOT / item["source"]) != item["source_sha256"] or file_sha256(ROOT / item["image"]) != item["image_sha256"]:
            raise ValueError(f"OCR source/image bytes differ for {item['id']}")
    if any(engine["status"]["exit_code"] for engine in ocr["engines"].values()):
        raise ValueError("An installed OCR engine failed its measurement")
    local = read_json(OUT / "components_local/summary.json")
    diagnostic = read_json(OUT / "components_local/diagnostics.json")
    if diagnostic != local["form_field_diagnostics"]:
        raise ValueError("Local diagnostic receipt differs from summary")
    for run in local["runs"]:
        release = OUT / "components_local" / run["id"] / "release"
        for group, digest in run["file_sha256"].items():
            if file_sha256(release / f"{group}.jsonl") != digest:
                raise ValueError(f"Local output digest differs: {run['id']}/{group}")
    expanded = read_json(OUT / "downstream/expanded_summary.json")
    for path, digest in expanded["inputs"].items():
        if file_sha256(ROOT / path) != digest:
            raise ValueError(f"Frozen downstream input differs: {path}")
    for profile in expanded["profiles"].values():
        if file_sha256(Path(profile["release"]) / "SHA256SUMS") != profile["release_sha256"]:
            raise ValueError("Downstream release receipt differs")
    verified = read_json(OUT / "verification.json")
    verified.update(markdown_links_verified=links, protected_diff_empty=protected)
    verified["followup"] = {"tables_checked": list(tables), "py_compile_scripts": compiled, "test_command": command,
                             "tests_exit_code": tested.returncode, "ocr_sources": sources,
                             "ocr_images": len(sample["samples"]), "ocr_engines": list(ocr["engines"]),
                             "local_profiles": 4, "sealed_test_sources_accessed": False,
                             "local_form_diagnostics": {key: value for key, value in diagnostic.items() if key != "details"},
                             "downstream_input_hashes_verified": len(expanded["inputs"]),
                             "downstream_profiles": list(expanded["profiles"]),
                             "report_sha256": file_sha256(DOCUMENT), "environment": {"python": sys.executable, **required}}
    write_json(OUT / "verification.json", verified)
    print(f"Verified {len(links)} links, {len(tables)} follow-up tables and compiled {len(compiled)} scripts. Requested tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
