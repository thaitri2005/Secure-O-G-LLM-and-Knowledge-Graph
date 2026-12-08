"""Audit full K1 extraction with both PyMuPDF import names blocked in a fresh process."""
from __future__ import annotations

import argparse
import importlib
from importlib.abc import MetaPathFinder
import json
from pathlib import Path
import subprocess
import sys

BLOCKED = frozenset({"fitz", "pymupdf"})
ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))


class ReaderBlocker(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".", 1)[0] in BLOCKED:
            raise ModuleNotFoundError(f"disabled PDF reader: {fullname}", name=fullname)
        return None


def block_readers() -> list[str]:
    loaded = sorted(name for name in sys.modules if name.split(".", 1)[0] in BLOCKED)
    if loaded:
        raise RuntimeError(f"blocked PDF readers already loaded: {loaded}")
    sys.meta_path.insert(0, ReaderBlocker())
    verified = []
    for name in sorted(BLOCKED):
        try:
            importlib.import_module(name)
        except ModuleNotFoundError as error:
            if error.name != name:
                raise
            verified.append(name)
        else:
            raise RuntimeError(f"PDF reader remains importable: {name}")
    return verified


def export_without_readers(target: Path) -> dict:
    verified = block_readers()
    print(f"Verified ModuleNotFoundError for {', '.join(verified)}", flush=True)
    from scripts.run_track_a_ablation import SPEC, export_cached, read_json

    spec = read_json(SPEC)
    result = export_cached(spec, read_json(ROOT / spec["base_config"]), target)
    return {"verified_module_not_found": verified, "release_id": result["release"]}


def field_changes(base: dict, other: dict) -> dict:
    return {key: {"base": base[key], "pdfium": other[key]} for key in sorted(base.keys() & other.keys())
            if base[key] != other[key]} | {
        key: {"base": base[key]} for key in sorted(base.keys() - other.keys())
    } | {key: {"pdfium": other[key]} for key in sorted(other.keys() - base.keys())}


def cell_changes(base: list[list], other: list[list]) -> list[dict]:
    def by_position(grid):
        return {(row, col): cell for row, cells in enumerate(grid) for col, cell in enumerate(cells)}

    left, right = by_position(base), by_position(other)
    return [dict(row=row, column=col,
                 **({"base": left[row, col]} if (row, col) in left else {}),
                 **({"pdfium": right[row, col]} if (row, col) in right else {}))
            for row, col in sorted(left.keys() | right.keys())
            if (row, col) not in left or (row, col) not in right or left[row, col] != right[row, col]]


def reader_paths(row: dict | None) -> list[str]:
    if not row:
        return []
    return sorted({part["source_ref"] for part in row.get("parts") or [] if part.get("source_ref")})


def page_findings(row: dict | None, manifest: dict) -> list[dict]:
    if not row:
        return []
    return [finding for finding in manifest.get("table_findings", {}).get(row["file_id"], [])
            if finding.get("page") in row["pages"]]


def record_details(base: Path, pdfium: Path, comparison: dict) -> dict:
    from scripts.compare_k1_releases import GROUPS, rows
    from scripts.run_track_a_ablation import read_json

    base_manifest, pdfium_manifest = (read_json(release / "manifest.json") for release in (base, pdfium))
    details = {}
    for group, key in GROUPS.items():
        diff = comparison["groups"][group]
        left = {row[key]: row for row in rows(base, group)}
        right = {row[key]: row for row in rows(pdfium, group)}
        changes = []
        for ident in sorted(set(diff["ids_only_in_base"] + diff["ids_only_in_other"] + diff["records_changed"])):
            a, b = left.get(ident), right.get(ident)
            item = {"id": ident, "status": "added" if a is None else "removed" if b is None else "changed"}
            if a is None or b is None:
                item["record"] = b if a is None else a
            else:
                item["fields"] = field_changes(a, b)
            if group == "tables":
                item["cell_changes"] = cell_changes((a or {}).get("grid", []), (b or {}).get("grid", []))
                item["source_refs"] = {"base": reader_paths(a), "pdfium": reader_paths(b)}
                item["page_findings"] = {"base": page_findings(a, base_manifest), "pdfium": page_findings(b, pdfium_manifest)}
            changes.append(item)
        details[group] = changes
    return details


def metric_delta(base: dict, pdfium: dict) -> dict:
    from fractions import Fraction

    result = {}
    for kind in sorted(base.keys() | pdfium.keys()):
        a, b = base.get(kind), pdfium.get(kind)
        delta = None
        if a and b and a["denominator"] and b["denominator"]:
            delta = Fraction(b["numerator"], b["denominator"]) - Fraction(a["numerator"], a["denominator"])
        result[kind] = {"base": a, "pdfium": b, "delta_exact": str(delta) if delta is not None else None,
                        "delta_percentage_points": float(delta * 100) if delta is not None else None}
    return result


def case_metric_changes(base: dict, pdfium: dict) -> dict:
    first = {case["case_id"]: case for case in base["cases"]}
    other = {case["case_id"]: case for case in pdfium["cases"]}
    changes = {}
    for ident in sorted(first.keys() & other.keys()):
        a, b = first[ident], other[ident]
        fields = ("status", "reason", "defective", "actual_reader", "metrics")
        diff = field_changes({key: a[key] for key in fields}, {key: b[key] for key in fields})
        if diff:
            changes[ident] = diff
    return changes


def markdown(report: dict) -> str:
    comparison = report["comparison_summary"]
    lines = ["# K1 export without PyMuPDF", "",
             f"**{comparison['identical_files']}/{comparison['files_total']} files byte-identical.** "
             f"Comparison exit code {report['comparison_exit_code']}.",
             "", "A fresh Python process confirmed ModuleNotFoundError for both fitz and pymupdf before exporting.",
             "", *[f"- {item}" for item in report["reader_behavior"]], "",
             "## Gold score deltas", "", "| Case kind | Baseline | PDFium | Exact rate delta |",
             "|---|---:|---:|---:|"]
    for kind, values in report["gold_metric_delta"].items():
        counts = [f"{score['numerator']}/{score['denominator']}" if score else "n/a"
                  for score in (values["base"], values["pdfium"])]
        lines.append(f"| {kind} | {' | '.join(counts)} | {values['delta_exact'] or 'n/a'} |")
    lines.append("")
    for ident, change in report["gold_case_metric_changes"].items():
        a = change.get("metrics", {}).get("base", {})
        b = change.get("metrics", {}).get("pdfium", {})
        if "correct" in a and "correct" in b and a["correct"] != b["correct"]:
            lines.append(f"- `{ident}` changed from {a['predicted']} to {b['predicted']} (gold: {a['expected']}).")
    lines.extend(["", "## File and record differences", "",
                  f"Different files: {', '.join(comparison['different_files']) or 'none'}.",
                  f"Files only in baseline: {', '.join(comparison['only_in_base']) or 'none'}.",
                  f"Files only in PDFium export: {', '.join(comparison['only_in_other']) or 'none'}.",
                  "", "| Records | Baseline | PDFium | Added | Removed | Changed |",
                  "|---|---:|---:|---:|---:|---:|"])
    for group, diff in comparison["groups"].items():
        lines.append(f"| {group} | {diff['base']} | {diff['other']} | {diff['ids_only_in_other']} | "
                     f"{diff['ids_only_in_base']} | {diff['records_changed']} |")
    changed_chunks = [row["fields"] for row in report["record_details"]["chunks"] if row["status"] == "changed"]
    lines.extend(["", f"Among the {len(changed_chunks)} changed same-ID chunks, "
                  f"{sum('text' in fields for fields in changed_chunks)} changed text and "
                  f"{sum('char_end' in fields for fields in changed_chunks)} changed their canonical end offset.",
                  "", f"Table cell positions changed, added or removed: {report['changed_cell_positions']}.",
                  "Positions are zero-based within each table ID. When an ID changes, its old and new grids "
                  "are accounted for as removed and added records.", "",
                  "Each table and chunk ID is listed below. The JSON includes exact cell values, record fields, "
                  "file hashes, reader provenance and all gold case metrics.", "", "[Full report](report.json)"])
    for group in ("tables", "chunks"):
        lines.extend(["", f"### {group.title()}", ""])
        for row in report["record_details"][group]:
            detail = ""
            if group == "tables":
                sources = row["source_refs"]
                before = ", ".join(f"`{ref}`" for ref in sources["base"]) or "absent"
                after = ", ".join(f"`{ref}`" for ref in sources["pdfium"]) or "absent"
                detail = f" ({len(row['cell_changes'])} cell positions, {before} → {after})"
            lines.append(f"- `{row['id']}` {row['status']}{detail}")
    return "\n".join(lines) + "\n"


def run_audit(target: Path, out: Path, *, report_only: bool = False) -> dict:
    from scripts.compare_k1_releases import compare, summary
    from scripts.run_track_a_ablation import SPEC, evaluate_release, read_json, score_totals, write_json

    spec = read_json(SPEC)
    base = ROOT / spec["baseline"]
    if report_only:
        previous = read_json(out / "report.json")
        proof = previous["worker"]
    else:
        completed = subprocess.run([sys.executable, __file__, "--worker", str(target)], cwd=ROOT, check=True,
                                   stdout=subprocess.PIPE, text=True, encoding="utf-8")
        proof = json.loads(completed.stdout.splitlines()[-1])
    if proof["verified_module_not_found"] != sorted(BLOCKED):
        raise ValueError("worker did not verify both blocked imports")
    comparison = compare(base, target)
    if report_only and previous["file_differences"] != comparison["files"]:
        raise ValueError("baseline or PDFium export differs from the recorded audit")
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "comparison.json", comparison)
    evaluated = {name: evaluate_release(spec, release, out) for name, release in (("base", base), ("pdfium", target))}
    a, b = (read_json(release / "manifest.json") for release in (base, target))
    if b.get("pdf_readers", {}).keys() != {"pdfium"}:
        raise ValueError("the candidate manifest did not record a PDFium-only reader set")
    if a["config"] != b["config"] or a["corpus_fingerprint"] != b["corpus_fingerprint"]:
        raise ValueError("reader comparison requires the same corpus fingerprint and configuration")
    records = record_details(base, target, comparison)
    report = {
        "worker": proof, "comparison_exit_code": int(not comparison["identical"]),
        "comparison_summary": summary(comparison),
        "file_differences": comparison["files"], "record_id_differences": comparison["groups"],
        "record_details": records, "manifest_changes": field_changes(a, b),
        "changed_cell_positions": sum(len(row["cell_changes"]) for row in records["tables"]),
        "gold_metric_delta": metric_delta(*(score_totals(evaluated[name]) for name in ("base", "pdfium"))),
        "gold_case_metric_changes": case_metric_changes(evaluated["base"], evaluated["pdfium"]),
        "gold_reports": {name: f"{Path(report['releases'][0]['path']).name}.json"
                         for name, report in evaluated.items()},
        "readers": {"base": a.get("pdf_readers"), "pdfium": b["pdf_readers"]},
        "reader_behavior": [
            "K1 includes reader versions in its package identity and manifest.",
            "Source-grid recovery uses PDFium rulings and glyphs without the PyMuPDF branch and its two-reader "
            "agreement check. Split-row repair uses the PDFium panel reader. Ruled-panel repair keeps the native "
            "table when its independent reader is unavailable.",
            "Rebuilt or retained tables can change paired chunk records and later IDs. Source references and "
            "changed fields show the observed difference for each ID. The audit does not isolate overlapping reader "
            "branches per cell.",
        ],
    }
    write_json(out / "report.json", report)
    (out / "report.md").write_text(markdown(report), encoding="utf-8", newline="\n")
    print(f"Audit complete: {report['comparison_summary']['identical_files']}/"
          f"{report['comparison_summary']['files_total']} files byte-identical")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    mode.add_argument("--report-only", action="store_true", help="re-score the exports from the recorded audit")
    args = parser.parse_args(argv)
    if args.worker is not None:
        print(json.dumps(export_without_readers(args.worker), sort_keys=True))
    else:
        from scripts.run_track_a_ablation import RELEASES

        run_audit(RELEASES / "zero-agpl-demo-v2", ROOT / "data/interim/eval/zero-agpl-v1", report_only=args.report_only)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
