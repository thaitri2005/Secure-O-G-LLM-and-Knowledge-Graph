"""Separate calibrated prevalence estimation from scenario-based fleet capacity."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys

from graph_builder.corpus import eval_metrics as metrics

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/interim/eval/judge-v1"


def prevalence(calibration: dict, flagged: int, reviewed: int, *, draws: int = 20000, seed: int = 41) -> dict:
    """Project an adjudicated record rate. Abstentions belong outside the flag denominator."""
    if not 0 <= flagged <= reviewed or draws <= 0:
        raise ValueError("flag counts and bootstrap draw count are inconsistent")
    result = {"flagged": flagged, "reviewed": reviewed, "observed_flag_rate": flagged / reviewed if reviewed else None,
              "observed_wilson_95": metrics.wilson(flagged, reviewed)}
    tn, fp, tp, fn = (calibration.get(key, 0) for key in ("TN", "FP", "TP", "FN"))
    if not reviewed or not (tp + fn) or not (tn + fp):
        return dict(result, status="UNINFORMATIVE_JUDGE", estimate=None, bootstrap_95=None,
                    reason="missing observed records or one calibration class")
    se, sp = tp / (tp + fn), tn / (tn + fp)
    kappa = (calibration.get("kappa") or {}).get("kappa")
    corrected = metrics.rogan_gladen(result["observed_flag_rate"], se, sp, kappa)
    result.update(sensitivity=se, specificity=sp, kappa=kappa, estimate=corrected["value"],
                  sensitivity_wilson_95=metrics.wilson(tp, tp + fn),
                  specificity_wilson_95=metrics.wilson(tn, tn + fp))
    if corrected["value"] is None:
        return dict(result, status="UNINFORMATIVE_JUDGE", bootstrap_95=None,
                    reason="calibration is undefined or sensitivity + specificity is at most one")

    import numpy as np

    rng = np.random.default_rng(seed)
    raw = rng.binomial(reviewed, result["observed_flag_rate"], draws) / reviewed
    # Half-count smoothing in the sampling model keeps perfect small samples from forcing zero uncertainty.
    sens = rng.binomial(tp + fn, (tp + .5) / (tp + fn + 1), draws) / (tp + fn)
    spec = rng.binomial(tn + fp, (tn + .5) / (tn + fp + 1), draws) / (tn + fp)
    usable = sens + spec > 1
    adjusted = np.clip((raw[usable] + spec[usable] - 1) / (sens[usable] + spec[usable] - 1), 0, 1)
    lo, hi = (float(q) for q in np.quantile(adjusted, [0.025, 0.975])) if len(adjusted) else (None, None)
    result.update(status="ESTIMATED", bootstrap_95={"low": lo, "high": hi, "usable_draws": int(usable.sum()),
                                                  "draws": draws, "seed": seed, "calibration_half_count": 0.5})
    return result


def capacity(documents: int, pages_per_doc: int, settings: dict, routed_share: float) -> dict:
    keys = ("pipeline_s_per_page", "cross_reader_s_per_page", "vlm_s_per_page", "human_s_per_page",
            "critical_share_of_routed", "pipeline_ram_gib", "cross_reader_ram_gib", "vlm_host_ram_gib",
            "vlm_vram_gib", "cpu_hour_usd", "gpu_hour_usd", "human_hour_usd")
    if documents < 1 or pages_per_doc < 1 or not 0 <= routed_share <= 1:
        raise ValueError("document count, pages per document or routed share is invalid")
    if any(type(settings[key]) not in (int, float) or not math.isfinite(settings[key]) or settings[key] < 0 for key in keys):
        raise ValueError("timings, capacities and unit prices must be finite nonnegative numbers")
    provenance = settings.get("provenance_s_per_page", 0)
    if type(provenance) not in (int, float) or not math.isfinite(provenance) or provenance < 0:
        raise ValueError("provenance timing must be finite and nonnegative")
    if not 0 <= settings["critical_share_of_routed"] <= 1 or not settings["human_s_per_page"]:
        raise ValueError("critical share must be in [0, 1] and human review time must be positive")
    pages = documents * pages_per_doc
    modes = {}
    for name, gpu_share, human_share, cpu_reader in (
        ("human_review", 0, 1, False),
        ("vlm_review", 1, 0, False),
        ("hybrid", routed_share, routed_share * settings["critical_share_of_routed"], True),
    ):
        cpu_pages_s = settings["pipeline_s_per_page"] + (settings["cross_reader_s_per_page"] + provenance if cpu_reader else 0)
        cpu_hours = pages * cpu_pages_s / 3600
        gpu_hours = pages * gpu_share * settings["vlm_s_per_page"] / 3600
        human_hours = pages * human_share * settings["human_s_per_page"] / 3600
        modes[name] = {
            "cpu_hours": cpu_hours, "gpu_hours": gpu_hours, "human_hours": human_hours,
            "gpu_pages": pages * gpu_share, "human_pages": pages * human_share,
            "peak_host_ram_gib_per_sequential_worker": max(
                settings["pipeline_ram_gib"], settings["cross_reader_ram_gib"] if cpu_reader else 0,
                settings["vlm_host_ram_gib"] if gpu_share else 0),
            "vram_gib_per_gpu_worker": settings["vlm_vram_gib"] if gpu_share else 0,
            "human_effort_reduction_pct": 100 * (1 - human_share),
            "estimated_cost_usd": (cpu_hours * settings["cpu_hour_usd"] + gpu_hours * settings["gpu_hour_usd"]
                                   + human_hours * settings["human_hour_usd"]),
        }
    return {"documents": documents, "pages_per_document": pages_per_doc, "pages": pages, "routed_share": routed_share,
            "assumptions": settings, "modes": modes}


def markdown(report: dict) -> str:
    p = report["reliability"]
    size = report["capacity"]
    def percent(value):
        return f"{value:.2%}" if value is not None else "unavailable"

    def interval(value):
        return f"{percent(value['low'])}–{percent(value['high'])}" if value and value.get("low") is not None else "unavailable"

    lines = ["# Track A scale projection", "",
             f"Scenario uses {size['documents']:,} PDFs and {size['pages']:,} pages.",
             "", f"Prevalence adjustment status **{p['status']}**.",
             f"Observed judge flags {p['flagged']}/{p['reviewed']} among adjudicated {report['record_scope']}.",
             f"Observed flag rate **{percent(p['observed_flag_rate'])}** with a 95% Wilson interval "
             f"of {interval(p['observed_wilson_95'])}.",
             f"Rogan–Gladen estimate **{percent(p['estimate'])}** with a 95% bootstrap interval "
             f"of {interval(p['bootstrap_95'])}.",
             f"Calibration compares {report['judge']} with {report['verification_status']} cases in the demo.",
             "", "The demo and reference cases are development samples. Fleet prevalence requires independently sampled, "
             "representative calibration and release records with the same decision unit. Bootstrap limits condition on "
             "draws with positive discrimination and do not account for cross-document or domain shift.",
             "", f"The hybrid route sends {size['routed_share']:.1%} of pages to the VLM under the measured demo signals.",
             "", "| Mode | CPU worker-hours | GPU worker-hours | Human hours | Peak worker RAM GiB | VRAM GiB | Human reduction | Cost USD |",
             "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for name, row in size["modes"].items():
        lines.append(f"| {name} | {row['cpu_hours']:,.1f} | {row['gpu_hours']:,.1f} | {row['human_hours']:,.1f} | "
                     f"{row['peak_host_ram_gib_per_sequential_worker']:.2f} | {row['vram_gib_per_gpu_worker']:.2f} | "
                     f"{row['human_effort_reduction_pct']:.2f}% | {row['estimated_cost_usd']:,.2f} |")
    lines.extend(["", "CPU hours are occupied worker time. RAM describes one sequential worker. GPU throughput, human "
                  "review times, GPU memory and unit pricing use the scenario assumptions recorded in the JSON.",
                  "", "[Inputs and calculations](scale_projection_100k.json)"])
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--observations", type=Path, required=True)
    parser.add_argument("--timings", type=Path, required=True)
    parser.add_argument("--judge", default="cross_reader")
    parser.add_argument("--verification-status", default="silver_reference")
    parser.add_argument("--documents", type=int, default=100000)
    parser.add_argument("--pages-per-document", type=int, default=20)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    try:
        evaluated, observations, settings = (
            json.loads(path.read_text(encoding="utf-8")) for path in (args.report, args.observations, args.timings))
        if observations["release_identity"] != evaluated["releases"][0]["identity"]:
            raise ValueError("observations and evaluator report name different releases")
        if observations.get("judge", "cross_reader") != args.judge:
            raise ValueError("observations and calibration belong to different judges")
        row = next((row for row in evaluated["judges"] if row["judge"] == args.judge
                    and row.get("verification_status") == args.verification_status), {})
        flagged = observations["records"].get("defective", 0)
        ok = observations["records"].get("ok", 0)
        settings["cross_reader_s_per_page"] = observations["elapsed_seconds"] / observations["pages"]
        report = {"judge": args.judge, "verification_status": args.verification_status,
                  "record_scope": observations["scope"], "observations": observations,
                  "reliability": prevalence(row.get("result") or {}, flagged, flagged + ok),
                  "capacity": capacity(args.documents, args.pages_per_document, settings,
                                       observations["hybrid_routed_pages"] / observations["pages"])}
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "scale_projection_100k.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        (args.out / "scale_projection_100k.md").write_text(markdown(report), encoding="utf-8")
        print(f"Projection written, {report['reliability']['status']}")
        return 0
    except (OSError, ValueError, KeyError, ZeroDivisionError) as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
