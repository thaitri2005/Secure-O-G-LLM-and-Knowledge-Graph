"""Export and score the registered Track A stages from cached Docling conversions."""
from __future__ import annotations

import argparse
from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import tempfile

from filelock import FileLock

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from scripts import compare_k1_releases as comparison, evaluate_track_a_ingestion as evaluator

SPEC = ROOT / "configs/benchmarks/track_a_ablation_v1.json"
RELEASES = ROOT / "data/interim/ablation"
REPORTS = ROOT / "data/interim/eval/ablation-v1"
SCORE_COLUMNS = {
    "table_grid": ("numeric exact", ("numeric", "exact")),
    "keyed_cells": ("keyed-cell exact", ("exact",)),
    "form_kv": ("exact form-pair recall", ("exact", "recall")),
    "page_phrases": ("phrase recall", ("recall",)),
    "table_join": ("correct joins", ("correct",)),
}


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def stage_configs(spec: dict, base: dict) -> dict[str, dict]:
    from graph_builder.corpus.k1_config import OPTIONAL_KEYS, validate_k1_config

    switches = {key for key in OPTIONAL_KEYS if key.startswith(("repair_", "recover_"))}
    config = {
        "document_types": deepcopy(base["document_types"]),
        "forms": deepcopy(spec["disabled_forms"]),
        "report_context": dict(deepcopy(base["report_context"]), document_types=[]),
        "table_rules": {},
        **dict.fromkeys(sorted(switches), False),
    }
    configs = {}
    for stage in spec["stages"]:
        for item in stage["add"]:
            key, separator, rule = item.partition(".")
            if separator:
                if rule in base.get(key, {}):
                    config[key][rule] = deepcopy(base[key][rule])
            elif key in base:
                config[key] = deepcopy(base[key])
        selected = deepcopy(base if stage.get("exact_base") else config)
        configs[stage["id"]] = validate_k1_config(selected)
    return configs


def export_cached(spec: dict, config: dict, target: Path, sidecar_out: Path | None = None) -> dict:
    from graph_builder.corpus.catalog import Corpus
    from graph_builder.corpus.k1_export import export_k1

    target.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(target.parent / f".{target.name}.lock")):
        with tempfile.TemporaryDirectory(prefix=f".{target.name}-", dir=target.parent) as staging:
            corpus = Corpus(ROOT / spec["corpus"])
            corpus.exports = Path(staging)
            legacy = ROOT / spec["legacy_chunks"] if spec.get("legacy_chunks") else None
            result = export_k1(corpus, target.name.lower(), ROOT / spec["models"], config,
                               legacy_chunks=legacy)
            release = Path(result["export"])
            if target.exists():
                if not comparison.compare(target, release)["identical"]:
                    raise ValueError(f"existing experiment release differs from fresh export: {target}")
            else:
                shutil.move(str(release), target)
            result["export"] = str(target)
            if sidecar_out is not None:
                from graph_builder.corpus.sidecars import write_sidecars

                result["sidecars"] = write_sidecars(release=target, out=sidecar_out, corpus=corpus,
                                                    export_findings=result, path="k1")
            return result


def display_path(path: Path) -> str:
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)


def evaluate_release(spec: dict, release: Path, report_dir: Path) -> dict:
    stem = report_dir / release.name
    out_json, out_md = stem.with_suffix(".json"), stem.with_suffix(".md")
    code = evaluator.main(["--gold", spec["gold"], "--release", display_path(release), "--raw", spec["raw"],
                           "--out-json", display_path(out_json), "--out-md", display_path(out_md), "--quiet"])
    if code != 0:
        raise ValueError(f"Track A evaluator exited {code} for {release.name}")
    report = read_json(out_json)
    if report["releases"][0]["package_status"] != "valid":
        raise ValueError(f"K1 validation failed for {release.name}")
    return report


def case_score(case: dict) -> tuple[int, int]:
    score = case["metrics"]
    for key in SCORE_COLUMNS[case["kind"]][1]:
        score = score[key]
    if case["kind"] == "table_join":
        return int(score), 1
    return score["numerator"], score["denominator"]


def score_totals(report: dict) -> dict:
    totals = defaultdict(lambda: [0, 0])
    for case in report["cases"]:
        if case["status"] == "EVALUATED" and case["counted"]:
            hits, total = case_score(case)
            score = totals[case["kind"]]
            score[0] += hits
            score[1] += total
    return {kind: dict(numerator=hits, denominator=total, value=hits / total if total else None)
            for kind, (hits, total) in totals.items()}


def downstream(release: Path) -> dict:
    from graphrag.data import load_chunks
    from graphrag.events import build_events
    from graphrag.scoring import normalize

    rows = comparison.rows(release, "chunks")
    daily = {row["doc_id"] for row in rows if "dailyreport" in row["doc_id"]}
    npt = {row["doc_id"] for row in rows if "-appx-23-" in row["doc_id"]}
    dates = {}
    for row in rows:
        date = (row.get("context") or {}).get("report_date")
        if row["doc_id"] in daily and date:
            for page in row.get("pages") or [row["page"]]:
                dates.setdefault((row["doc_id"], page), normalize(date))
    tables = comparison.rows(release, "tables")
    events, stats = build_events(load_chunks(sorted(daily | npt), release / "chunks.jsonl"),
                                 [table for table in tables if table["doc_id"] in daily | npt], dates)
    manifest = read_json(release / "manifest.json")
    daily_rows = [row for row in rows if row["doc_id"] in daily]
    daily_count = len(daily_rows)
    daily_context = sum(bool(row.get("context")) for row in daily_rows)
    context = sum(bool(row.get("context")) for row in rows)
    return {
        "chunks": len(rows), "tables": len(tables), "forms": manifest["counts"]["forms"],
        "chunks_with_context": context, "context_coverage_pct": 100 * context / len(rows),
        "daily_chunks": daily_count, "daily_chunks_with_context": daily_context,
        "daily_context_coverage_pct": 100 * daily_context / daily_count if daily_count else None,
        "drilling_events": stats.get("from operations tables", 0), "events": len(events),
        "npt_events": sum(event.npt_code is not None for event in events), "event_builder": stats,
    }


def markdown(summary: dict) -> str:
    columns = ["Stage", *(name for name, _ in SCORE_COLUMNS.values()), "Chunks", "Tables", "Forms",
               "Context %", "Drilling events", "NPT events", "Total events"]
    full = summary["full_comparison"]
    lines = ["# Track A progressive ablation", "",
             f"C4 baseline comparison: **{full['identical_files']}/{full['files_total']} files byte-identical**.",
             "", *[f"- {note}" for note in summary["method"]], "",
             "Gold columns are micro totals over counted, evaluated cases of each kind in the demo bundle. "
             "The reference cases are development evidence. Exact matches agree with their gold references.",
             "", "| " + " | ".join(columns) + " |", "| " + " | ".join(["---"] * len(columns)) + " |"]
    for row in summary["stages"]:
        scores = [row["gold_scores"].get(kind) for kind in SCORE_COLUMNS]
        results = [f"{score['numerator']}/{score['denominator']}" if score and score["denominator"] else "n/a"
                   for score in scores]
        b = row["track_b"]
        results.extend(str(b[key]) for key in ("chunks", "tables", "forms"))
        results.append(f"{b['context_coverage_pct']:.2f}")
        results.extend(str(b[key]) for key in ("drilling_events", "npt_events", "events"))
        lines.append("| " + " | ".join([row["id"], *results]) + " |")
    lines.extend(["", "[Visual spot-check](spotcheck.html)"])
    return "\n".join(lines) + "\n"


def report_stages(spec: dict, configs: dict[str, dict]) -> bool:
    from scripts.spotcheck_track_a_ablation import render_spotcheck

    REPORTS.mkdir(parents=True, exist_ok=True)
    rows, reports = [], {}
    for stage in spec["stages"]:
        name = stage["id"]
        release = RELEASES / name
        manifest = read_json(release / "manifest.json")
        if manifest["config"]["k1"] != configs[name]:
            raise ValueError(f"{name} does not match its registered configuration")
        reports[name] = scored = evaluate_release(spec, release, REPORTS)
        rows.append({"id": name, "description": stage["description"], "release": display_path(release),
                     "sha256sums_sha256": manifest_digest(release), "gold_coverage": scored["coverage"],
                     "gold_scores": score_totals(scored), "track_b": downstream(release),
                     "gold_report": f"{name}.json"})
    full = comparison.compare(ROOT / spec["baseline"], RELEASES / rows[-1]["id"])
    summary = {"method": spec["method"], "stages": rows, "full_comparison": comparison.summary(full)}
    write_json(REPORTS / "C4_baseline_comparison.json", full)
    write_json(REPORTS / "ablation_summary.json", summary)
    (REPORTS / "ablation_summary.md").write_text(markdown(summary), encoding="utf-8", newline="\n")
    render_spotcheck(spec, rows, reports, REPORTS / "spotcheck.html")
    print(f"C4 baseline comparison: {len(full['identical_files'])}/{len(full['files'])} files byte-identical")
    return full["identical"] and len(full["files"]) == spec["expected_full_files"]


def manifest_digest(release: Path) -> str:
    from graph_builder.corpus.store import file_sha256

    return file_sha256(release / "SHA256SUMS")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--stage", action="append", help="export only the named stages")
    mode.add_argument("--report-only", action="store_true", help="score all previously exported stages")
    args = parser.parse_args(argv)
    spec = read_json(SPEC)
    configs = stage_configs(spec, read_json(ROOT / spec["base_config"]))
    if args.stage and (unknown := sorted(set(args.stage) - configs.keys())):
        parser.error(f"unknown stages: {', '.join(unknown)}")
    if not args.report_only:
        for stage in args.stage or configs:
            print(f"Exporting {stage}", flush=True)
            export_cached(spec, configs[stage], RELEASES / stage,
                          REPORTS / "sidecars" / stage if stage == spec["stages"][-1]["id"] else None)
    return 0 if args.stage or report_stages(spec, configs) else 1


if __name__ == "__main__":
    raise SystemExit(main())
