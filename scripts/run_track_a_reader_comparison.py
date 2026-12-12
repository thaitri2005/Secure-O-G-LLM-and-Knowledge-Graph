"""Reproduce demo-v3 with PyMuPDF blocked and inspect the changed continuation decisions."""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import subprocess
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from scripts import compare_k1_releases as comparison, run_zero_agpl_audit as audit
from scripts.run_track_a_ablation import SPEC, export_cached, read_json, write_json
from scripts.run_track_a_component_ablation import OUT, PROFILE, configure_export_threads, evaluate, gold_counts

FOLDER = OUT / "readers"
TARGET = FOLDER / "pdfium" / "release"
BASE = OUT / "components/full/release"


def export_pdfium() -> None:
    blocked = audit.block_readers()
    threads = configure_export_threads()
    started = perf_counter()
    exported = export_cached(read_json(SPEC), read_json(PROFILE), TARGET)
    wall = perf_counter() - started
    write_json(FOLDER / "pdfium/export.json", exported)
    write_json(FOLDER / "pdfium/worker.json", {"blocked_imports": blocked, "wall_seconds": wall, "export_threads": threads})


def join_evidence(gold: dict, releases: dict, reports: dict, exports: dict, manifests: dict) -> list[dict]:
    matched = [{case["case_id"]: case for case in report["cases"]} for report in reports.values()]
    rows = []
    for case in gold["cases"]:
        if case["kind"] != "table_join":
            continue
        ident, pages = case["case_id"], case["page_numbers"]
        baseline, pdfium = [cases[ident] for cases in matched]
        if baseline["metrics"] == pdfium["metrics"]:
            continue
        item = {"case_id": ident, "pages": pages, "scoring": dict(zip(reports, (baseline, pdfium))), "paths": {}}
        sha = gold["sources"][case["source_key"]]["sha256"]
        for name, release in releases.items():
            file = next(doc for doc in manifests[name]["documents"] if doc["sha256"] == sha)
            doc_report = exports[name].get("table_join", {}).get(file["doc_id"], {})
            tables = [row for row in comparison.rows(release, "tables")
                      if row["file_id"] == file["file_id"] and set(row["pages"]) & set(pages)]
            decisions = [row for row in doc_report.get("decisions", [])
                         if set(row.get("evidence", {}).get("pages", [])) == set(pages)]
            findings = [row for row in manifests[name].get("table_findings", {}).get(file["file_id"], []) if row.get("page") in pages]
            item["paths"][name] = {"tables": tables, "findings": findings, "decisions": decisions,
                                   "document_join_report": doc_report if not decisions else None}
        rows.append(item)
    return rows


def recovery_counts(manifest: dict) -> dict:
    actions = Counter((finding["rule"], finding.get("action") or finding.get("reason") or "unspecified")
                      for findings in manifest.get("table_findings", {}).values() for finding in findings)
    return {f"{rule}/{action}": count for (rule, action), count in sorted(actions.items())}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        export_pdfium()
        return 0
    FOLDER.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, __file__, "--worker"], cwd=ROOT, check=True)
    proof = read_json(FOLDER / "pdfium/worker.json")
    if proof["blocked_imports"] != sorted(audit.BLOCKED):
        raise ValueError("The PDFium worker did not confirm both blocked imports")
    spec = read_json(SPEC)
    releases = {"dual_reader": BASE, "pdfium": TARGET}
    manifests = {name: read_json(path / "manifest.json") for name, path in releases.items()}
    a, b = manifests.values()
    if set(b["pdf_readers"]) != {"pdfium"} or a["config"] != b["config"] or a["corpus_fingerprint"] != b["corpus_fingerprint"]:
        raise ValueError("Reader audit inputs differ beyond the reader set")
    reports = {name: evaluate(spec, path, FOLDER / name)[0] for name, path in releases.items()}
    diff = comparison.compare(BASE, TARGET)
    records = audit.record_details(BASE, TARGET, diff)
    exports = {"dual_reader": read_json(BASE.parent / "export.json"), "pdfium": read_json(TARGET.parent / "export.json")}
    scores = {name: gold_counts(report) | {key: manifests[name]["counts"][key] for key in ("tables", "chunks", "forms")}
              for name, report in reports.items()}
    results = {"worker": proof, "readers": {name: manifest["pdf_readers"] for name, manifest in manifests.items()},
               "scores": scores, "comparison": diff, "record_details": records,
               "recoveries": {name: recovery_counts(manifest) for name, manifest in manifests.items()},
               "case_metric_changes": audit.case_metric_changes(*reports.values()),
               "changed_joins": join_evidence(read_json(ROOT / spec["gold"]), releases, reports, exports, manifests)}
    archives = {"dual_reader": ROOT / spec["baseline"], "pdfium": ROOT / "data/interim/ablation/zero-agpl-demo-v2"}
    if all((path / "manifest.json").is_file() for path in archives.values()):
        results["archived_demo_v2"] = {}
        for name, path in archives.items():
            manifest = read_json(path / "manifest.json")
            results["archived_demo_v2"][name] = {"counts": manifest["counts"], "pdf_readers": manifest.get("pdf_readers"),
                                                 "recoveries": recovery_counts(manifest), "release": str(path)}
    write_json(FOLDER / "summary.json", results)
    metrics = list(scores["dual_reader"])
    lines = ["# Demo-v3 PDF reader comparison", "", "Both PyMuPDF import aliases raised ModuleNotFoundError in a fresh "
             "process. The K1 configuration and cached corpus fingerprint matched across exports.", "",
             "| Measure | Dual reader | PDFium only |", "|---|---:|---:|"]
    for key in metrics:
        values = ["/".join(map(str, row[key])) if isinstance(row[key], list) else str(row[key]) for row in scores.values()]
        lines.append(f"| {key} | " + " | ".join(values) + " |")
    lines.extend(["", "[Table, chunk and join evidence](summary.json)"])
    (FOLDER / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
