"""Sweep registered geometry settings and verify the separate gold-building tolerance."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from importlib.metadata import version
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from graph_builder.corpus.k1_config import load_k1_config, validate_k1_config
from graph_builder.corpus.store import file_sha256
from scripts import build_track_a_gold as builder
from scripts.compare_k1_releases import rows as package_rows
from scripts.run_track_a_component_ablation import (OUT, PROFILE, ReaderLayouts, configure_export_threads,
                                                   evaluate, gold_counts)
from scripts.run_track_a_ablation import SPEC, export_cached, read_json, write_json

EVAL = "configs/benchmarks/track_a_eval_v1.json"
GOLD_SPEC = "configs/benchmarks/track_a_gold_v1.spec.json"
SWEEPS = {
    "table_join.boundary.bottom_gap_max_frac": (0.06, 0.09, 0.12, 0.16, 0.20),
    "table_join.continuity.header_x_tolerance_rel": (0.015, 0.02, 0.03, 0.05, 0.08),
    "table_join.continuity.series_min_rows": (3, 4, 5, 6, 8),
    "table_rules.operations_summary.tolerances.docling_overlap": (0.3, 0.4, 0.5, 0.6, 0.7),
    "form_blocks.geometry.value_phrase_gap_em": (1.5, 2.0, 2.5, 3.0, 4.0),
    "band_tolerance_pt": (1.0, 1.5, 2.0, 3.0, 4.0),
}


def option(config: dict, path: str) -> tuple[dict, str]:
    parts = path.split(".")
    for part in parts[:-1]:
        config = config[part]
    return config, parts[-1]


def cache_source_recovery() -> dict:
    """Memoize source-grid results on complete, unchanged inputs within the sweep."""
    from graph_builder.corpus import source_grids
    from graph_builder.corpus.eval_gold import canonical_sha256
    from graph_builder.corpus.text_layer import cached_word_count

    original = source_grids.repair_document
    results = {}
    stats = {"hits": 0, "misses": 0}

    def recover(pdf, pages, chunks, tables, doc_id, max_chars, get_native, **options):
        # get_native reads the same immutable Docling work folder for each PDF in this sweep.
        counts = [cached_word_count(pdf, page["page"]) for page in pages]
        key = canonical_sha256([str(pdf), pages, chunks, tables, doc_id, max_chars, options, counts])
        if key in results:
            stats["hits"] += 1
            return deepcopy(results[key])
        stats["misses"] += 1
        outcome = original(pdf, pages, chunks, tables, doc_id, max_chars, get_native, **options)
        results[key] = deepcopy(outcome)
        return outcome

    source_grids.repair_document = recover
    return stats


def verify_text_layer(spec: dict, config: dict) -> list[dict]:
    gold = read_json(ROOT / spec["gold"])
    cases = {case["case_id"]: case for case in gold["cases"]}
    output = []
    for entry in read_json(ROOT / GOLD_SPEC)["text_layer_cases"]:
        case_id = entry["case_id"]
        source = gold["sources"][entry["source_key"]]
        pdf = ROOT / spec["raw"] / source["original_name"]
        if builder.sha256_bytes(pdf) != source["sha256"]:
            raise ValueError(f"PDF differs from the gold source for {case_id}")
        try:
            truth, extraction, bbox = builder.text_layer_case(entry, pdf, config, version("pypdfium2"), source["sha256"])
        except builder.BuildError as error:
            output.append({"case_id": case_id, "verified": False, "reason": str(error)})
        else:
            output.append({"case_id": case_id, "verified": True, "matches_frozen_truth": truth == cases[case_id]["ground_truth"],
                           "bbox": bbox, "extraction": extraction})
    return output


def markdown(rows: list[dict]) -> str:
    lines = ["# Demo-v3 threshold sensitivity", "", "Gold rates are exact numerator/denominator pairs. "
             "At the registered K1 values the full component-run release is reused. The evaluation setting is also "
             "tested against the PDF text-layer gold verification code.", "",
             "| Option | Value | Joins | Numeric exact | Form KV | Tables | Gold text-layer verification |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for row in rows:
        metrics = ["/".join(map(str, row["metrics"][key])) for key in ("joins", "numeric_exact", "form_kv")]
        verified = row.get("gold_verification")
        count = f"{sum(item['verified'] for item in verified)}/{len(verified)}" if verified is not None else "—"
        value = str(row["value"]) + (" (registered)" if row["registered"] else "")
        lines.append(f"| `{row['option']}` | {value} | " + " | ".join(metrics) + f" | {row['tables']} | {count} |")
    return "\n".join(lines) + "\n"


def diagnostics(out: Path, full: Path) -> dict:
    report = read_json(full.parent / "export.json")
    joined = [dict(row, doc_id=doc) for doc, item in report["table_join"].items()
              for row in item["decisions"] if row["decision"] == "joined"]
    tables = {row["table_id"]: row for row in package_rows(full, "tables")}
    changes = []
    for row in package_rows(out / "series_min_rows/3/release", "tables"):
        base = tables.get(row["table_id"], {})
        fields = {key: [base.get(key), row.get(key)] for key in base.keys() | row.keys() if base.get(key) != row.get(key)}
        if fields:
            changes.append({"table_id": row["table_id"], "fields": fields})
    ops = {}
    for value in SWEEPS["table_rules.operations_summary.tolerances.docling_overlap"]:
        point = out / "docling_overlap" / str(value) / "export.json"
        exported = read_json(point) if point.is_file() else report
        ops[str(value)] = dict(Counter(row.get("action") or row.get("reason") or "unspecified"
                                       for row in exported["table_repairs"]))
    return {"joined_pairs": joined, "largest_joined_bottom_gap_frac": max(row["evidence"]["ends_page_body"]["gap_frac"]
                                                                        for row in joined),
            "series_min_rows_three_changes": changes, "ops_summary_actions_by_overlap": ops}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", action="store_true", help="reuse completed points")
    parser.add_argument("--reuse-reader-layout", action="store_true", help="reuse precomputed page layout inference")
    args = parser.parse_args()
    threads = configure_export_threads()
    recovery_cache = cache_source_recovery()
    out = OUT / "sensitivity"
    summary_path = out / "summary.json"
    previous = read_json(summary_path) if args.resume and summary_path.is_file() else {}
    full = OUT / "components/full/release"
    profile = load_k1_config(PROFILE)
    eval_config = read_json(ROOT / EVAL)
    if read_json(full / "manifest.json")["config"]["k1"] != profile:
        raise ValueError("The full component-run release differs from the registered K1 profile")
    spec = read_json(SPEC)
    layouts = ReaderLayouts(OUT / "reader_layouts.json", ROOT / spec["corpus"], threads) if args.reuse_reader_layout else None
    full_report = read_json(full.parent / "evaluation.json")
    reference = {case["case_id"]: case["metrics"] for case in full_report["cases"] if case["counted"]}
    groups = ("tables", "forms", "chunks")
    digests = {group: file_sha256(full / f"{group}.jsonl") for group in groups}
    rows = []
    repeated = 0
    for key, values in SWEEPS.items():
        is_eval = key == "band_tolerance_pt"
        base = eval_config if is_eval else profile
        section, leaf = option(base, key)
        registered = section[leaf]
        if registered not in values:
            raise ValueError(f"Registered value {registered} is absent from the sweep for {key}")
        for value in values:
            folder = out / leaf / str(value)
            receipt = folder / "run.json"
            if args.resume and receipt.is_file():
                rows.append(read_json(receipt))
                continue
            print(f"Measuring {key}={value}", flush=True)
            repeated += 1
            config = deepcopy(base)
            section, leaf = option(config, key)
            section[leaf] = value
            folder.mkdir(parents=True, exist_ok=True)
            config_file = folder / "config.json"
            write_json(config_file, config)
            release, exported = full, None
            if not is_eval and value != registered:
                release = folder / "release"
                exported = export_cached(spec, validate_k1_config(config), release)
                write_json(folder / "export.json", exported)
                if layouts:
                    layouts.save()
            report, code = evaluate(spec, release, folder, config=config_file if is_eval else None)
            row = {"option": key, "value": value, "registered": value == registered,
                   "metrics": gold_counts(report), "evaluation_exit": code,
                   "tables": report["releases"][0]["k1_validate"]["counts"]["tables"],
                   "record_counts": report["releases"][0]["k1_validate"]["counts"],
                   "same_record_files": {group: file_sha256(release / f"{group}.jsonl") == digests[group] for group in groups},
                   "changed_cases": [case["case_id"] for case in report["cases"]
                                     if case["counted"] and case["metrics"] != reference[case["case_id"]]]}
            if is_eval:
                row["gold_verification"] = verify_text_layer(spec, config)
            write_json(receipt, row)
            rows.append(row)
    if not repeated and "source_recovery_cache" in previous:
        recovery_cache = previous["source_recovery_cache"]
    write_json(summary_path, {"runs": rows, "source_recovery_cache": recovery_cache})
    write_json(out / "diagnostics.json", diagnostics(out, full))
    (out / "summary.md").write_text(markdown(rows), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
