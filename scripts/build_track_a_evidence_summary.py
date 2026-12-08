"""Distill measured Track A evidence into a deterministic, repository-safe snapshot."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from scripts.run_track_a_ablation import case_score
from scripts.run_track_a_judge import atomic_json
from scripts.spotcheck_local_holdout import outcome, wanted_cases

DEFAULT = ROOT / "configs/benchmarks/track_a_evidence_summary_v1.json"
EVAL = "data/interim/eval"


class Inputs:
    def __init__(self, root: Path):
        self.root = root
        self.digests: dict[str, str] = {}

    def read(self, path: str) -> bytes:
        payload = (self.root / path).read_bytes()
        self.digests[path] = hashlib.sha256(payload).hexdigest()
        return payload

    def json(self, path: str) -> dict:
        return json.loads(self.read(path))

    def report(self, path: str) -> dict:
        return self.json(f"{EVAL}/{path}")


def fields(row: dict, keys: tuple[str, ...]) -> dict:
    return {key: row[key] for key in keys if key in row}


def profile_coverage(report: dict) -> dict:
    return fields(report["coverage"], ("total", "evaluated", "not_in_release", "not_evaluated", "by_group"))


def seen_experiments(inputs: Inputs) -> dict:
    ablation = inputs.report("ablation-v1/ablation_summary.json")
    ocr = inputs.report("ablation-v1/permit_rapidocr.json")
    inputs.read(f"{EVAL}/ablation-v1/spotcheck.html")
    audit = inputs.report("zero-agpl-v1/report.json")
    release = inputs.report("demo-v3/report.json")
    comparison = inputs.report("demo-v3/comparison.json")
    validation = inputs.report("demo-v3/validation.json")
    immutable = inputs.json("data/interim/k1/demo-v2/manifest.json")
    groups = audit["comparison_summary"]["groups"]
    exact = audit["gold_case_metric_changes"]
    changed = sum("text" in row.get("fields", {}) for row in audit["record_details"]["chunks"])
    demo = release["releases"][0]
    multi = [row["metrics"].get("row_drop") for row in release["aggregates"] if row["stratum"] == "multipage_table"
             and row["group"] == "demo_release"]
    multi = [metric for metric in multi if metric]
    return {
        "ablation": {
            "stages": [dict(fields(stage, ("id", "description", "gold_scores", "sha256sums_sha256", "gold_coverage")),
                            track_b=stage["track_b"],
                            context_coverage_display=f"{stage['track_b']['context_coverage_pct']:.2f}")
                       for stage in ablation["stages"]],
            "full_comparison": fields(ablation["full_comparison"], ("identical", "identical_files", "files_total",
                                                                     "sha256sums_equal")),
            "permit_rapidocr": fields(ocr, ("critical_count", "critical_matches", "source_sha256")),
        },
        "pdfium_only": {
            "readers": audit["readers"],
            "blocked_imports": audit["worker"]["verified_module_not_found"],
            "comparison": fields(audit["comparison_summary"], ("identical_files", "files_total", "different_files")),
            "tables": groups["tables"],
            "chunks": groups["chunks"],
            "same_id_chunks_with_changed_text": changed,
            "same_id_chunks_with_changed_end_offset": sum("char_end" in row.get("fields", {})
                                                          for row in audit["record_details"]["chunks"]),
            "changed_join_cases": sorted(key for key, row in exact.items()
                                         if "correct" in row.get("metrics", {}).get("base", {})
                                         and row["metrics"]["base"]["correct"] != row["metrics"]["pdfium"]["correct"]),
            "gold_metrics": audit["gold_metric_delta"],
        },
        "demo_v2": {"reader_versions": immutable["pdf_readers"], "counts": immutable["counts"],
                    "sha256sums_sha256": hashlib.sha256(inputs.read("data/interim/k1/demo-v2/SHA256SUMS")).hexdigest()},
        "demo_v3": {
            "identity": demo["identity"], "sha256sums_sha256": demo["sha256sums_sha256"], "gold_sha256": release["gold"]["sha256"],
            "coverage": profile_coverage(release),
            "validation": fields(validation, ("status", "counts", "page_rebuild_matches", "page_rebuild_total", "errors")),
            **fields(comparison, ("previously_passing", "regressions", "gold_baseline", "gold_candidate",
                                   "drops_baseline", "drops_baseline_guarded", "drops_candidate", "track_b_baseline",
                                   "track_b_candidate", "triage_baseline_guarded", "exit_codes")),
            "multipage_rows_dropped": sum(metric["numerator"] for metric in multi),
            "multipage_rows_total": sum(metric["denominator"] for metric in multi),
            "gates": {identifier: change for identifier, change in comparison["gates"].items()
                      if identifier in ("a4-gold-silent-record-drop", "b-cost-keyed", "b-multipage-row-drop",
                                        "b-page-text-recall", "e4-triage-human-recall")},
        },
    }


def local_holdout(inputs: Inputs, gold: dict) -> dict:
    directory = "local-non-demo"
    builds = {profile: inputs.report(f"{directory}/build_{profile}.json") for profile in ("v2", "v3")}
    cases = wanted_cases(gold, builds["v2"])
    reports = {profile: inputs.report(f"{directory}/report_{profile}.json") for profile in ("v2", "v3", "combined_v3")}
    inputs.read(f"{EVAL}/{directory}/spotcheck_unseen.html")
    external = [row for row in gold["cases"] if row["case_id"].startswith(("oc-e53-", "oc-e56-"))
                and not gold["sources"][row["source_key"]].get("local_pdf")]
    per_profile = {}
    for profile in ("v2", "v3"):
        report = reports[profile]
        lookup = {row["case_id"]: row for row in report["cases"]}
        per_case = {}
        for case in cases:
            row = lookup[case["case_id"]]
            metrics = None
            if row["status"] == "EVALUATED":
                numerator, denominator = case_score(row)
                metrics = {"numerator": numerator, "denominator": denominator}
            per_case[case["case_id"]] = {"kind": row["kind"], "status": outcome(row), "scorer_status": row["status"],
                                         "reason": row["reason"], "primary_metric": metrics,
                                         "counted": row["counted"], "reference_source": row["reference_source"]}
            if row["status"] == "EVALUATED" and row["kind"] == "table_grid":
                per_case[case["case_id"]].update(
                    dimensions=row["metrics"]["dimension"],
                    header_alignment=fields(row["metrics"]["header_alignment"], ("numerator", "denominator")),
                    record_drop=fields(row["metrics"]["record_drop"], ("numerator", "denominator")),
                )
        build = builds[profile]
        validated = inputs.report(f"{directory}/validation_{profile}.json")
        completeness, = report["completeness"].values()
        per_profile[profile] = {
            "k1_config_sha256": build["k1_config_sha256"], "conversion_fingerprint": build["fingerprint"],
            "corpus_config_sha256": build["corpus_config_sha256"], "release": build["release"],
            "build_outcomes": dict(Counter(row["status"] for row in build["documents"])),
            "case_outcomes": dict(Counter(row["status"] for row in per_case.values())),
            "cases": per_case, "coverage": profile_coverage(report), "gold_sha256": report["gold"]["sha256"],
            "validation": fields(validated, ("counts", "errors", "status", "page_rebuild_matches", "page_rebuild_total")),
            "completeness": fields(completeness, ("silent_empty_pages", "gold_record_drops")),
            "judges": report["judges"],
        }
    combined = reports["combined_v3"]
    gates = inputs.report(f"{directory}/gates_combined_v3.json")
    inventory = ("files", "pages", "chunks", "parents", "tables", "forms")
    identical = [name for name in inventory if
                 inputs.read(f"data/interim/k1-eval/local-non-demo-v2/{name}.jsonl")
                 == inputs.read(f"data/interim/k1-eval/local-non-demo-v3/{name}.jsonl")]
    return {"expected_documents": builds["v2"]["expected_documents"],
            "completed_documents": builds["v2"]["completed_documents"],
            "conversion_deadline_seconds": builds["v2"]["per_doc_timeout_seconds"],
            "documents": [fields(row, ("source_key", "bytes", "source_sha256", "pages", "status", "conversion_seconds",
                                       "error_detail")) for row in builds["v2"]["documents"]],
            "external_not_in_raw": [row["case_id"] for row in external],
            "external_not_in_raw_count": len(external),
            "profiles": per_profile, "identical_k1_record_files": identical,
            "combined": {"coverage": profile_coverage(combined), "judges": combined["judges"],
                         "gate_outcomes": dict(Counter(gate["status"] for gate in gates)),
                         "unmet_gates": [gate for gate in gates if gate["status"].startswith("NOT MET")]},
            "sidecars": inputs.report(f"{directory}/sidecars_verification_v3.json"),
            "exit_codes": inputs.report(f"{directory}/evaluation_status.json")}


def license_summary(inputs: Inputs) -> dict:
    audit = inputs.json("data/interim/licenses/track_a_licenses.json")
    packages = []
    for package in audit["packages"]:
        row = fields(package, ("package", "version", "status", "licence", "licence_source", "location_kind",
                               "import_location_kind", "lock_pin", "flags"))
        row["other_copies"] = [fields(copy, ("version", "location_kind")) for copy in package.get("other_copies", [])]
        packages.append(row)
    return {
        "packages": packages,
        "ocr_models": [dict(file=Path(row["path"]).name, **fields(row, ("engine", "bytes", "sha256", "licence")))
                       for row in audit["ocr_models"]],
        "docling_weights": [fields(row, ("repository", "revision", "licence", "status", "weights"))
                            for row in audit["docling_weights"]],
    }


def build(root: Path = ROOT) -> dict:
    data = Inputs(root)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    gold = data.json("configs/benchmarks/track_a_gold_v1.json")
    result = {"schema_version": "track_a_evidence/1", "git_head": head,
              "gold_cases": len(gold["cases"]),
              "gold_verification_status": dict(Counter(case["verification_status"] for case in gold["cases"]))}
    result.update(seen_experiments(data))
    result["local_holdout"] = local_holdout(data, gold)
    report = data.report("judge-v1/report.json")
    result["judge_calibration"] = {"coverage": profile_coverage(report), "gold_sha256": report["gold"]["sha256"],
                                    "judges": report["judges"]}
    scale = data.report("judge-v1/scale_projection_100k.json")
    result["scale_projection"] = {**scale["capacity"], **fields(scale, ("judge", "verification_status")),
                                  "observations": scale["observations"],
                                  "reliability": scale["reliability"],
                                  "estimate_pct_display": f'{scale["reliability"]["estimate"] * 100:.2f}',
                                  "bootstrap_pct_display": [f'{scale["reliability"]["bootstrap_95"][key] * 100:.2f}'
                                                            for key in ("low", "high")],
                                  "routed_pct_display": f'{scale["capacity"]["routed_share"] * 100:.1f}',
                                  "worker_hours_display": {
                                      mode: {key: f'{row[key]:.1f}' for key in ("cpu_hours", "gpu_hours", "human_hours")}
                                      for mode, row in scale["capacity"]["modes"].items()
                                  },
                                  "hybrid_human_effort_display": f'{scale["capacity"]["modes"]["hybrid"]["human_effort_reduction_pct"]:.1f}'}
    result["license_audit"] = license_summary(data)
    result["inputs_sha256"] = dict(sorted(data.digests.items()))
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = build()
        if args.check:
            if json.loads(args.out.read_bytes()) != result:
                raise ValueError("tracked evidence differs from the measured inputs")
            print("check ok: evidence matches measured inputs")
        else:
            atomic_json(args.out, result)
            print(f"wrote {args.out} ({len(result['inputs_sha256'])} hashed inputs)")
        return 0
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
