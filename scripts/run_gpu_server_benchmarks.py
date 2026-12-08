"""Run the checkpointed Track A visual-judge benchmark on an OpenAI-compatible server."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from urllib.error import URLError
from urllib.request import Request, build_opener

from filelock import FileLock

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from graph_builder.corpus import eval_gold
from graph_builder.corpus.judge_runner import NoRedirect, endpoint
from scripts import evaluate_track_a_ingestion, project_track_a_scale_reliability as projector
from scripts import run_track_a_judge as judge_cli
from scripts.track_a_eval_workflow import allocate_cases, merge_judges

OUT = ROOT / "data/interim/eval/gpu-vlm-v1"
TIMINGS = ROOT / "data/interim/eval/judge-v1/capacity_timing_inputs.json"
EVIDENCE = ROOT / "configs/benchmarks/track_a_evidence_summary_v1.json"
DEFAULT_RELEASES = (ROOT / "data/interim/ablation/demo-v3", ROOT / "data/interim/k1-eval/local-non-demo-v3")
PROJECTION = "scale_projection_100k_vlm"


def preflight(url: str, key: str | None, timeout: float) -> dict:
    models_url = url.removesuffix("/chat/completions") + "/models"
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    request = Request(models_url, headers=headers)
    with build_opener(NoRedirect()).open(request, timeout=timeout) as response:
        data = json.load(response)
    if not isinstance(data.get("data"), list):
        raise ValueError("server models response has no data list")
    return {"status": "reachable", "listed_models": len(data["data"])}


def checkpoint_count(path: Path) -> int:
    if not path.is_file():
        return 0
    with path.open("rb") as stream:
        lines = sum(line.endswith(b"\n") for line in stream)
    return max(0, lines - 1)


def timing_settings(path: Path | None) -> dict:
    if path is not None:
        return json.loads(path.read_bytes())
    if TIMINGS.is_file():
        return json.loads(TIMINGS.read_bytes())
    return json.loads(EVIDENCE.read_bytes())["scale_projection"]["assumptions"]


def calibration(report: dict, release_count: int) -> dict:
    """Take the scored human cohort when available, otherwise the silver cohort, with explicit abstentions."""
    results = {}
    for row in report["judges"]:
        if row.get("status") != "computed":
            continue
        metrics = row["result"]
        kappa = metrics["kappa"]
        attempted = kappa["n"] + kappa["abstained"]
        results.setdefault(row["judge"], {})[row["verification_status"]] = {
            "n": kappa["n"], "abstained": kappa["abstained"],
            "abstention_rate": kappa["abstained"] / attempted if attempted else None,
            "kappa": kappa["kappa"], "sensitivity": metrics["recall"]["value"],
            "specificity": metrics["specificity"]["value"], "precision": metrics["precision"]["value"],
        }
    tiers = results.get("openai_vlm", {})
    human = tiers.get("human_verified", {})
    primary = "human_verified" if human.get("n") else "silver_reference"
    return {"verification_status": primary, "releases": release_count, "judges": results}


def verified_sidecars(release: eval_gold.Release) -> Path | None:
    for candidate in (ROOT / "data/interim/qa" / release.path.name,
                      ROOT / "data/interim/eval/local-non-demo/sidecars_v3"):
        if eval_gold.load_caveats(candidate, release)[0] is not None:
            return candidate
    return None


def steps(args, paths: list[Path], url: str, api_key: str | None, manifest: dict, manifest_path: Path) -> None:
    def record(step: str, value: dict) -> None:
        manifest["steps"][step] = value
        judge_cli.atomic_json(manifest_path, manifest)
        print(f"{step}: {value['status']}", flush=True)

    out = args.out_dir
    settings = timing_settings(args.timings)
    record("preflight", preflight(url, api_key, args.timeout))
    gold = eval_gold.load_gold(args.gold)
    releases = [eval_gold.Release(path, str(path)) for path in paths]
    batches = allocate_cases(gold, releases)
    manifests = [release.sha256sums_sha256 for release in releases]
    previous = manifest.get("release_checksums")
    if previous is not None and previous != manifests:
        raise ValueError("release checksums changed since this run began")
    manifest["release_checksums"] = manifests
    judge_cli.atomic_json(manifest_path, manifest)
    if not any(batches):
        raise ValueError("no gold cases belong to the selected releases")
    shards, cross_shards, scans = [], [], []
    for index, (release, cases) in enumerate(zip(releases, batches), 1):
        if not cases:
            continue
        sidecars = verified_sidecars(release)
        common = ["--release", str(release.path), "--gold", str(args.gold), "--raw", str(args.raw)]
        case_args = [item for case in cases for item in ("--case-id", case)]
        checkpoint = out / f"checkpoint_{index}.jsonl"
        shard = out / f"judge_vlm_{index}.json"
        step = f"vlm_{index}"
        timing = manifest["steps"].get(step, {})
        before = checkpoint_count(checkpoint)
        started = perf_counter()
        code = None
        try:
            vlm = ["--backend", "openai_vlm", "--base-url", url, "--model", args.model, "--params-b", str(args.params_b),
                   "--checkpoint", str(checkpoint), "--out", str(shard), "--concurrency", str(args.concurrency),
                   "--timeout", str(args.timeout), "--max-retries", str(args.max_retries)]
            if args.api_key_env:
                vlm += ["--api-key-env", args.api_key_env]
            if not args.allow_larger_model:
                vlm.append("--enforce-budget")
            code = judge_cli.main([*common, *case_args, *vlm])
        finally:
            added = max(0, checkpoint_count(checkpoint) - before)
            record(step, {"status": "complete" if code == 0 else "incomplete", "cases": len(cases),
                          "timed_cases": timing.get("timed_cases", 0) + added,
                          "timed_seconds": timing.get("timed_seconds", 0) + (perf_counter() - started if added else 0),
                          "checkpoint": checkpoint.name, "resumed_cases": before,
                          "exit_code": code})
        if code:
            raise RuntimeError(f"visual judge exited {code} for release {index}")
        shards.append(shard)
        cross, stats = out / f"judge_cross_reader_{index}.json", out / f"cross_reader_stats_{index}.json"
        if not cross.is_file() or not stats.is_file() or manifest["steps"].get(f"cross_reader_{index}", {}).get("status") != "complete":
            cross_args = ["--backend", "cross_reader", "--out", str(cross), "--release-stats", str(stats)]
            if sidecars:
                cross_args += ["--sidecars", str(sidecars)]
            code = judge_cli.main([*common, *case_args, *cross_args])
            if code:
                raise RuntimeError(f"cross-reader exited {code} for release {index}")
        scan = json.loads(stats.read_bytes())
        scans.append(scan)
        cross_shards.append(cross)
        record(f"cross_reader_{index}", {"status": "complete", "cases": len(cases), "provenance": bool(sidecars)})

    merged_path, cross_path = out / "judge_vlm.jsonl", out / "judge_cross_reader.json"
    merged = merge_judges(shards, merged_path)
    merge_judges(cross_shards, cross_path)
    report = out / "report.json"
    eval_args = [item for path in paths for item in ("--release", str(path))]
    code = evaluate_track_a_ingestion.main(["--gold", str(args.gold), "--raw", str(args.raw), *eval_args,
                                           "--judge", str(merged_path), "--judge", str(cross_path),
                                           "--out-json", str(report), "--out-md", str(out / "report.md"), "--quiet"])
    if code != 0:
        raise RuntimeError(f"evaluator exited {code}")
    results = calibration(json.loads(report.read_bytes()), len(releases))
    judge_cli.atomic_json(out / "calibration.json", results)
    record("calibration", {"status": "complete", "verification_status": results["verification_status"]})
    measured = [item for key, item in manifest["steps"].items() if key.startswith("vlm_")]
    timed_cases = sum(item["timed_cases"] for item in measured)
    seconds_per_case = sum(item["timed_seconds"] for item in measured) / timed_cases if timed_cases else None
    if seconds_per_case is not None:
        settings["vlm_s_per_page"] = seconds_per_case
    counter = Counter(row["verdict"] for row in merged["verdicts"])
    observations = {"release_identity": releases[0].identity, "release_identities": [r.identity for r in releases],
                    "judge": "openai_vlm", "records": dict(counter), "pages": sum(scan["pages"] for scan in scans),
                    "scope": "gold-scoped visual verdicts (shared calibration cohort)",
                    "hybrid_routed_pages": sum(scan["hybrid_routed_pages"] for scan in scans),
                    "elapsed_seconds": sum(scan["elapsed_seconds"] for scan in scans),
                    "effective_vlm_ms_per_case": 1000 * seconds_per_case if seconds_per_case is not None else None,
                    "timed_vlm_cases": timed_cases}
    observed_file, timing_file = out / "observations.json", out / "timings.json"
    judge_cli.atomic_json(observed_file, observations)
    judge_cli.atomic_json(timing_file, settings)
    with TemporaryDirectory(prefix=".projection-", dir=out) as stage:
        code = projector.main(["--report", str(report), "--observations", str(observed_file), "--timings", str(timing_file),
                               "--judge", "openai_vlm", "--verification-status", results["verification_status"],
                               "--out", stage])
        if code:
            raise RuntimeError(f"scale projector exited {code}")
        report_json = json.loads((Path(stage) / "scale_projection_100k.json").read_bytes())
        report_json["calibration"] = results
        cap = report_json["capacity"]
        mode = cap["modes"]["human_review"]
        tier1_cpu = cap["modes"]["hybrid"]["cpu_hours"]
        cap["modes"]["cross_reader_only"] = dict(
            mode, cpu_hours=tier1_cpu, human_pages=0, human_hours=0, human_effort_reduction_pct=100,
            peak_host_ram_gib_per_sequential_worker=max(settings["pipeline_ram_gib"], settings["cross_reader_ram_gib"]),
            estimated_cost_usd=tier1_cpu * settings["cpu_hour_usd"])
        judge_cli.atomic_json(out / f"{PROJECTION}.json", report_json)
        caveat = ("\nThe CPU-only scenario prices detection without an escalation workflow. "
                  "Visual timing is effective wall time per new completion at the requested concurrency. "
                  "Capacity assumes one visual case per routed page. The prevalence demonstration shares the "
                  "calibration cohort and cannot establish fleet prevalence.\n")
        markdown = projector.markdown(report_json).replace("scale_projection_100k.json", PROJECTION + ".json")
        (out / f"{PROJECTION}.md").write_text(markdown + caveat, encoding="utf-8", newline="\n")
    record("projection", {"status": "complete", "vlm_ms_per_case": observations["effective_vlm_ms_per_case"]})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY", help="empty for a server without authentication")
    parser.add_argument("--model", required=True)
    parser.add_argument("--params-b", type=float, required=True)
    parser.add_argument("--model-license", help="optional declared license identifier")
    parser.add_argument("--allow-larger-model", action="store_true")
    parser.add_argument("--releases", type=Path, nargs="+")
    parser.add_argument("--raw", type=Path, default=ROOT / "data/raw")
    parser.add_argument("--gold", type=Path, default=judge_cli.GOLD)
    parser.add_argument("--out-dir", type=Path, default=OUT)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--max-retries", type=int, default=3)
    parser.add_argument("--timings", type=Path, help="override the measured CPU inputs and cost assumptions")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        if not math.isfinite(args.params_b) or args.params_b < 0 or (args.params_b > 8 and not args.allow_larger_model):
            raise ValueError("model size must be finite and within the 8B budget unless --allow-larger-model is set")
        if args.concurrency < 1 or args.max_retries < 0 or not math.isfinite(args.timeout) or args.timeout <= 0:
            raise ValueError("invalid concurrency, retries or request timeout")
        paths = [path.resolve() for path in (args.releases or [p for p in DEFAULT_RELEASES if p.is_dir()])]
        url = endpoint(args.base_url)
        plan = {"endpoint": url, "model": args.model, "params_b": args.params_b,
                "model_license": args.model_license or ("Apache-2.0" if args.model == "Qwen/Qwen2.5-VL-7B-Instruct" else "UNKNOWN"),
                "releases": [path.as_posix() for path in paths], "raw": args.raw.resolve().as_posix(),
                "gold": args.gold.resolve().as_posix(), "gold_sha256": eval_gold.sha256_lf(args.gold),
                "allow_larger_model": args.allow_larger_model, "concurrency": args.concurrency}
        destination = args.out_dir.resolve()
        if not paths or len(set(paths)) != len(paths) or any(not (path / "manifest.json").is_file() for path in paths):
            raise ValueError("select distinct existing K1 releases")
        if any(destination.is_relative_to(path) or path.is_relative_to(destination) for path in paths):
            raise ValueError("output must be separate from the input releases")
        if args.dry_run:
            print(json.dumps({"status": "dry-run", "plan": plan, "concurrency": args.concurrency,
                              "steps": ["preflight", "checkpointed judges", "calibration", "scale projection"]}, indent=2))
            return 0
        key = os.environ.get(args.api_key_env) if args.api_key_env else None
        if args.api_key_env and not key:
            raise ValueError(f"API key environment variable is unset: {args.api_key_env}")
        if key and any(not 33 <= ord(char) <= 126 for char in key):
            raise ValueError("API key must be a printable token without whitespace")
        destination.mkdir(parents=True, exist_ok=True)
        path = destination / "manifest.json"
        with FileLock(str(destination / ".benchmark.lock"), timeout=0):
            manifest = {"schema_version": "track_a_gpu_benchmark/1", "plan": plan, "steps": {}}
            if path.is_file():
                if not args.resume:
                    raise ValueError("run already exists; use --resume or a separate --out-dir")
                manifest = json.loads(path.read_bytes())
                if manifest["plan"] != plan:
                    raise ValueError("resume plan differs from the original run")
            elif any(destination.glob("checkpoint_*.jsonl")):
                raise ValueError("found checkpoints without their run manifest")
            manifest.update(status="running", concurrency=args.concurrency)
            judge_cli.atomic_json(path, manifest)
            try:
                steps(args, paths, url, key, manifest, path)
            except (Exception, KeyboardInterrupt):
                manifest["status"] = "incomplete"
                judge_cli.atomic_json(path, manifest)
                raise
            manifest["status"] = "complete"
            judge_cli.atomic_json(path, manifest)
        return 0
    except (OSError, URLError, ValueError, RuntimeError, eval_gold.InputError, KeyError, TypeError) as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
