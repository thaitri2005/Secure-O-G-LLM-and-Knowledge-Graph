"""Build and score the frozen local non-demo profiles, sharing one conversion corpus."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from graph_builder.corpus import eval_gold, k1_validate
from graph_builder.corpus.sidecars import verify_sidecars
from scripts import evaluate_track_a_ingestion, run_track_a_judge, spotcheck_local_holdout
from scripts.track_a_eval_workflow import allocate_cases, merge_judges

OUT = ROOT / "data/interim/eval/local-non-demo"
RELEASE_ROOT = ROOT / "data/interim/k1-eval"
DEMO = ROOT / "data/interim/ablation/demo-v3"
CONFIGS = (ROOT / "configs/corpus/k1.json", ROOT / "configs/corpus/candidates/k1_demo_v3.json")


def command(*parameters: str) -> None:
    print("$ python " + " ".join(parameters), flush=True)
    subprocess.run([sys.executable, *parameters], cwd=ROOT, check=True)


def build(args) -> list[Path]:
    releases = [RELEASE_ROOT / f"local-non-demo-{name}" for name in ("v2", "v3")]
    if args.report_only:
        return releases
    for index, (name, path, profile) in enumerate(zip(("v2", "v3"), releases, CONFIGS)):
        command("scripts/build_track_a_eval_release.py", "--gold", str(args.gold), "--raw", str(args.raw),
                "--models", str(args.models), "--corpus", str(args.corpus), "--per-doc-timeout", str(args.per_doc_timeout),
                "--k1-config", str(profile), "--name", path.name, "--out", str(path), "--replace",
                "--manifest-out", str(args.out_dir / f"build_{name}.json"),
                "--sidecar-out", str(args.out_dir / f"sidecars_{name}"), *(("--export-only",) if index else ()))
    return releases


def verify_local(args, paths: list[Path]) -> dict:
    for name, path in zip(("v2", "v3"), paths):
        validated = k1_validate.summary(path)
        run_track_a_judge.atomic_json(args.out_dir / f"validation_{name}.json", validated)
        print(f"{name}: K1 validation {validated['status']}, {len(validated['errors'])} errors", flush=True)
        if validated["status"] != "pass":
            raise ValueError(f"{name} failed K1 validation")
        side_dir = args.out_dir / f"sidecars_{name}"
        if not args.report_only or not (side_dir / "qa-ledger.json").is_file():
            command("-m", "graph_builder.corpus", "qa", str(args.corpus), "--release", str(path),
                    "--out", str(side_dir), "--fidelity", "--annotations")
    destination = args.out_dir / "sidecars_v3"
    ok, reason, native = verify_sidecars(paths[1], destination)
    required = {"template_decisions.json", "security_metadata.jsonl"}
    if not ok or not required <= native["files"].keys():
        raise ValueError(f"v3 sidecars incomplete: {reason}")
    # Standalone emits security and provenance; template decisions come from the captured K1 build.
    with TemporaryDirectory(prefix=".standalone-sidecars-", dir=args.out_dir) as temp:
        command("-m", "graph_builder.corpus", "sidecars", str(args.corpus), "--release", str(paths[1]), "--out", temp)
        ok, reason, standalone = verify_sidecars(paths[1], Path(temp))
        if not ok:
            raise ValueError(f"standalone sidecars did not verify: {reason}")
        common = set(native["files"]) & set(standalone["files"])
        if "security_metadata.jsonl" not in common or any(native["files"][file]["sha256"] != standalone["files"][file]["sha256"]
                                                        for file in common):
            raise ValueError("standalone metadata differs from the K1 export sidecars")
    evidence = {"status": "VERIFIED", "k1_files": sorted(native["files"]),
                "standalone_equal_files": sorted(common),
                "security_rows": native["files"]["security_metadata.jsonl"]["rows"],
                "template_documents": native["counts"]["template_decisions"]["documents"]}
    run_track_a_judge.atomic_json(args.out_dir / "sidecars_verification_v3.json", evidence)
    return evidence


def evaluate(args, paths: list[Path]) -> dict:
    gold = eval_gold.load_gold(args.gold)
    scopes = [eval_gold.Release(path, str(path)) for path in (DEMO, paths[1])]
    assigned = allocate_cases(gold, scopes)
    shards = []
    for name, release, cases in zip(("demo_v3", "v3"), scopes, assigned):
        with TemporaryDirectory(prefix=".judge-", dir=args.out_dir) as temp:
            payload = Path(temp) / "judge.json"
            parameters = [item for case in cases for item in ("--case-id", case)]
            code = run_track_a_judge.main(["--backend", "cross_reader", "--release", str(release.path), "--raw",
                                           str(args.raw), "--gold", str(args.gold), "--out", str(payload), *parameters])
            if code:
                raise RuntimeError(f"cross-reader exited {code} for {name}")
            destination = args.out_dir / f"judge_cross_reader_{name}.jsonl"
            merge_judges([payload], destination)
            shards.append(destination)
    combined = args.out_dir / "judge_cross_reader_combined_v3.jsonl"
    merge_judges(shards, combined)
    prefix = ["--gold", str(args.gold), "--raw", str(args.raw), "--quiet"]
    demo_qa = ROOT / "data/interim/qa/demo-v3"
    side_v2 = args.out_dir / "sidecars_v2"
    side_v3 = args.out_dir / "sidecars_v3"
    tasks = [
        ("v2", ["--release", str(paths[0]), "--qa-ledger", str(side_v2 / "qa-ledger.json"), "--sidecars", str(side_v2)]),
        ("v3", ["--release", str(paths[1]), "--qa-ledger", str(side_v3 / "qa-ledger.json"), "--sidecars", str(side_v3),
                "--judge", str(shards[1])]),
        ("combined_v3", ["--release", str(DEMO), "--release", str(paths[1]), "--judge", str(combined),
                         "--qa-ledger", str(demo_qa / "qa-ledger.json"), "--qa-ledger", str(side_v3 / "qa-ledger.json"),
                         "--sidecars", str(demo_qa), "--sidecars", str(side_v3),
                         "--gates", str(ROOT / "configs/benchmarks/track_a_gates_v1.json"),
                         "--gates-out", str(args.out_dir / "gates_combined_v3.json")]),
    ]
    statuses = {}
    for label, parameters in tasks:
        code = evaluate_track_a_ingestion.main([*prefix, *parameters, "--out-json", str(args.out_dir / f"report_{label}.json"),
                                               "--out-md", str(args.out_dir / f"report_{label}.md")])
        statuses[label] = code
        if code not in (0, 1) or (code == 1 and label != "combined_v3"):
            raise RuntimeError(f"evaluation {label} exited {code}")
    return statuses


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gold", type=Path, default=run_track_a_judge.GOLD)
    parser.add_argument("--raw", type=Path, default=ROOT / "data/raw")
    parser.add_argument("--models", type=Path, default=ROOT / "data/interim/ocr_models")
    parser.add_argument("--corpus", type=Path, default=ROOT / "data/interim/k1-eval-corpus")
    parser.add_argument("--per-doc-timeout", type=float, default=1500)
    parser.add_argument("--out-dir", type=Path, default=OUT)
    parser.add_argument("--report-only", action="store_true", help="use the two existing frozen evaluation builds")
    args = parser.parse_args(argv)
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    os.environ.setdefault("MKL_NUM_THREADS", "4")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    try:
        paths = build(args)
        verify_local(args, paths)
        statuses = evaluate(args, paths)
        spotcheck_local_holdout.render(args.out_dir, args.gold, args.raw, paths)
        run_track_a_judge.atomic_json(args.out_dir / "evaluation_status.json", statuses)
        print(json.dumps(statuses, sort_keys=True))
        return statuses["combined_v3"]
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError, eval_gold.InputError) as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
