"""Evaluate K1 releases against the frozen Track A gold manifest (WS1, design 2.6).

    python scripts/evaluate_track_a_ingestion.py --gold configs/benchmarks/track_a_gold_v1.json \
        --release data/interim/k1/demo-v2 [--release data/interim/k1-eval/eval-local-v1 ...] \
        [--qa-ledger data/interim/qa/demo-v2/qa-ledger.json] [--sidecars DIR] [--judge FILE ...] [--raw data/raw] \
        [--overlay FILE ...] [--config configs/benchmarks/track_a_eval_v1.json] [--gates FILE] \
        [--out-json PATH] [--out-md PATH] [--gates-out PATH]

Writes report.json (keys sorted, no timestamp) and report.md, and prints the Markdown. Exit codes: 0 written;
2 invalid input (nothing written); 1 only with --gates when a blocking gate is measured and not met.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from graph_builder.corpus import eval_gold

REPO = eval_gold.REPO


def resolve(path: str | None) -> Path | None:
    if path is None:
        return None
    candidate = Path(path)
    return candidate if candidate.is_absolute() else (Path.cwd() / candidate)


def inside(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--gold", required=True)
    parser.add_argument("--release", action="append", required=True)
    parser.add_argument("--qa-ledger", action="append", default=[])
    parser.add_argument("--sidecars", action="append", default=[])
    parser.add_argument("--judge", action="append", default=[])
    parser.add_argument("--raw")
    parser.add_argument("--overlay", action="append", default=[])
    parser.add_argument("--config")
    parser.add_argument("--gates")
    parser.add_argument("--out-json")
    parser.add_argument("--out-md")
    parser.add_argument("--gates-out", help="write the measured gate results as JSON")
    parser.add_argument("--quiet", action="store_true", help="do not print the Markdown")
    args = parser.parse_args(argv)
    releases = [(resolve(p), p) for p in args.release]
    ledgers = [resolve(p) for p in args.qa_ledger]
    sidecar_dirs = [resolve(p) for p in args.sidecars]
    try:
        if args.gates_out and not args.gates:
            raise eval_gold.InputError("--gates-out requires --gates")
        for name in ("out_json", "out_md", "gates_out"):
            value = getattr(args, name)
            if value and any(inside(resolve(value), path) for path, _ in releases):
                raise eval_gold.InputError(f"--{name.replace('_', '-')} {value}: output must be outside every --release")
        report, markdown, failed = eval_gold.evaluate(
            resolve(args.gold), releases, cfg_path=resolve(args.config),
            qa_ledger=(ledgers[0] if len(ledgers) == 1 else (ledgers or None)),
            sidecars=(sidecar_dirs[0] if len(sidecar_dirs) == 1 else (sidecar_dirs or None)),
            judges=[resolve(p) for p in args.judge], raw=resolve(args.raw),
            overlays=[resolve(p) for p in args.overlay], gates=resolve(args.gates),
            command="python scripts/evaluate_track_a_ingestion.py " + " ".join(argv))
    except eval_gold.InputError as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 2
    default = REPO / "data/interim/eval" / report["gold"]["name"] / report["releases"][0]["identity"][:12]
    out_json = resolve(args.out_json) or default / "report.json"
    out_md = resolve(args.out_md) or default / "report.md"
    outputs = [(out_json, json.dumps(report, sort_keys=True, ensure_ascii=False, indent=1) + "\n"), (out_md, markdown)]
    if args.gates_out:
        outputs.append((resolve(args.gates_out), json.dumps(report["gates"], sort_keys=True, ensure_ascii=False,
                                                             indent=1) + "\n"))
    if len({path.resolve() for path, _ in outputs}) != len(outputs):
        print("ERROR report output paths must be distinct", file=sys.stderr)
        return 2
    for path, text in outputs:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    if not args.quiet:
        sys.stdout.reconfigure(encoding="utf-8")
        print(markdown)
    print(f"wrote {out_json} and {out_md}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
