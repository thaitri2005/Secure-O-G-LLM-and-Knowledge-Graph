"""Run a source-bound Track A judge and write evaluator-compatible verdicts."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextlib import nullcontext
from functools import partial
import json
from math import isfinite
import os
from pathlib import Path
import sys
from time import perf_counter

from filelock import FileLock

from graph_builder.corpus import eval_gold as evaluation, judge_runner as judge
from graph_builder.corpus.text_layer import source_document_cache

ROOT = evaluation.REPO
PROMPT = ROOT / "configs/benchmarks/track_a_judge_prompt_v1.json"
GOLD = ROOT / "configs/benchmarks/track_a_gold_v1.json"
OUT = ROOT / "data/interim/eval/judge-v1"


def atomic_json(path: Path, data: dict) -> None:
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as stream:
        name = Path(stream.name)
        try:
            stream.write((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            name.unlink()
            raise
    try:
        name.replace(path)
    finally:
        name.unlink(missing_ok=True)


def append_line(stream, item: dict) -> None:
    stream.write((json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
    stream.flush()
    os.fsync(stream.fileno())


def load_checkpoint(stream, binding: dict, known_cases: set[str]) -> dict:
    stream.seek(0)
    completed = {}
    count = 0
    while True:
        offset = stream.tell()
        line = stream.readline()
        if not line:
            break
        if not line.endswith(b"\n"):
            stream.seek(offset)
            stream.truncate()
            break
        count += 1
        record = json.loads(line)
        if count == 1:
            if record != {"run": binding}:
                raise ValueError("checkpoint belongs to a different gold, release, model or rubric")
            continue
        case = record["case_id"]
        if case not in known_cases or case in completed:
            raise ValueError(f"invalid or duplicate checkpoint case {case}")
        completed[case] = judge.verdict(case, record["verdict"], record["rationale"])
    if not count:
        append_line(stream, {"run": binding})
    return completed


def case_jobs(cases: list[dict], gold: dict, release, raw: Path, minimum: float):
    sources = {}
    for case in cases:
        sha = gold["sources"][case["source_key"]]["sha256"]
        file = release.by_sha.get(sha)
        if file is None:
            yield judge.verdict(case["case_id"], "abstain", "The source is outside the selected release.")
            continue
        if sha not in sources:
            pdf = (raw / file["original_name"]).resolve()
            if not pdf.is_relative_to(raw.resolve()) or not pdf.is_file() or evaluation.sha256_file(pdf) != sha:
                raise ValueError(f"missing or changed release PDF: {file['original_name']}")
            sources[sha] = pdf
        yield judge.case_evidence(case, release, file["file_id"], sources[sha], minimum)


def execute(jobs, backend, concurrency: int):
    """Yield completions promptly and limit in-flight requests to the configured concurrency."""
    jobs = iter(jobs)
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        pending = set()
        exhausted, failure = False, None
        while pending or not exhausted:
            while not exhausted and len(pending) < concurrency:
                try:
                    item = next(jobs)
                except StopIteration:
                    exhausted = True
                except Exception as error:
                    exhausted, failure = True, error
                else:
                    if isinstance(item, dict):
                        yield item
                    else:
                        pending.add(pool.submit(backend, item))
            if pending:
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for result in done:
                    try:
                        item = result.result()
                    except Exception as error:
                        exhausted, failure = True, failure or error
                    else:
                        yield item
        if failure:
            raise failure


def release_scan(release, raw: Path, caveats: Path | None = None) -> dict:
    """Measure numeric/form record flags and hybrid page routing across the full release."""
    started = perf_counter()
    statuses = Counter()
    page_flags = set()
    by_file = {f["file_id"]: [] for f in release.files}
    for kind, group, id_key in (("table_grid", release.tables, "table_id"), ("form_kv", release.forms, "form_id")):
        for row in group:
            by_file[row["file_id"]].append((kind, row, id_key))
    for file in release.files:
        fid = file["file_id"]
        path = (raw / file["original_name"]).resolve()
        if not path.is_relative_to(raw.resolve()) or not path.is_file() or evaluation.sha256_file(path) != file["sha256"]:
            raise ValueError(f"missing or changed release PDF: {file['original_name']}")
        with source_document_cache(path):
            for kind, row, id_key in by_file[fid]:
                pages = tuple(row.get("pages") or [row["page"]])
                evidence = judge.Evidence(row[id_key], kind, path, pages, None, [row])
                result = judge.cross_reader(evidence)["verdict"]
                statuses[result] += 1
                if result != "ok":
                    page_flags.update((fid, page) for page in pages)
    caveat_pages = set()
    if caveats:
        records, status = evaluation.load_caveats(caveats, release)
        if records is None:
            raise ValueError(f"cannot verify provenance sidecars: {status}")
        groups = {row["record_id"]: row for row in records["rows"]}
        for collection, key in ((release.tables, "table_id"), (release.forms, "form_id"), (release.chunks, "chunk_id")):
            for row in collection:
                caveat = groups.get(row[key])
                if caveat:
                    for item in caveat["caveats"]:
                        if item["tag"] in {"multipage_stitch", "header_carried", "rotated_source"}:
                            continue
                        pages = [item["evidence"]["page"]] if item["evidence"].get("page") else row.get("pages") or [row.get("page")]
                        caveat_pages.update((row["file_id"], page) for page in pages if page is not None)
    return {"release_identity": release.identity, "scope": "tables and forms", "records": dict(statuses),
            "pages": len(release.pages), "reader_routed_pages": len(page_flags), "caveat_pages": len(caveat_pages),
            "hybrid_routed_pages": len(page_flags | caveat_pages), "elapsed_seconds": perf_counter() - started}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("cross_reader", "openai_vlm"), required=True)
    parser.add_argument("--gold", type=Path, default=GOLD)
    parser.add_argument("--release", type=Path, default=ROOT / "data/interim/k1/demo-v2")
    parser.add_argument("--raw", type=Path, default=ROOT / "data/raw")
    parser.add_argument("--prompt", type=Path, default=PROMPT)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--case-id", action="append", default=[])
    parser.add_argument("--base-url")
    parser.add_argument("--api-key-env")
    parser.add_argument("--model")
    parser.add_argument("--params-b", type=float)
    parser.add_argument("--enforce-budget", action="store_true")
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--max-retries", type=int, default=3)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--release-stats", type=Path, help="also measure the cross-reader on all tables and forms")
    parser.add_argument("--sidecars", type=Path, help="verified provenance sidecars for hybrid page routing")
    args = parser.parse_args(argv)
    if args.concurrency < 1 or args.max_retries < 0 or not isfinite(args.timeout) or args.timeout <= 0:
        parser.error("concurrency and timeout must be positive and max-retries nonnegative")
    args.out = args.out or OUT / f"{args.backend}_verdicts.json"
    paths = [path.resolve() for path in (args.out, args.checkpoint, args.release_stats) if path is not None]
    if len(set(paths)) != len(paths) or any(path.is_relative_to(args.release.resolve()) for path in paths):
        parser.error("output paths must be distinct and outside the release")
    try:
        gold = evaluation.load_gold(args.gold)
        release = evaluation.Release(args.release, str(args.release))
        if release.validator()["status"] != "pass":
            raise ValueError("selected release did not pass K1 validation")
        cases = {case["case_id"]: case for case in gold["cases"]}
        selected = list(dict.fromkeys(args.case_id)) or list(cases)
        if unknown := set(selected) - cases.keys():
            raise ValueError(f"unknown case IDs: {', '.join(sorted(unknown))}")
        metadata = {"name": args.backend, "kind": "model"}
        url = None
        if args.backend == "openai_vlm":
            if not args.base_url or not args.model or not args.checkpoint or args.params_b is None:
                raise ValueError("openai_vlm requires --base-url, --model, --params-b and --checkpoint")
            if not isfinite(args.params_b) or args.params_b < 0 or (args.enforce_budget and args.params_b > 8):
                raise ValueError("model size is invalid or exceeds the enforced 8B budget")
            url = judge.endpoint(args.base_url)
            key = os.environ.get(args.api_key_env) if args.api_key_env else None
            if args.api_key_env and not key:
                raise ValueError(f"API key environment variable is unset: {args.api_key_env}")
            prompt = evaluation.load_json(args.prompt, "judge rubric")
            metadata.update(model=args.model, params_b=args.params_b, prompt_sha256=evaluation.sha256_lf(args.prompt))
            backend = partial(judge.openai_vlm, prompt=prompt, url=url, model=args.model, api_key=key,
                              timeout=args.timeout, max_retries=args.max_retries)
        else:
            backend = judge.cross_reader
            metadata["run_note"] = "Deterministic source comparison with no learned model."
            if args.concurrency != 1:
                raise ValueError("cross_reader uses one PDFium worker")
        gold_info = {"name": gold["name"], "sha256": gold["_sha256"]}
        binding = {"gold": gold_info, "release": release.identity, "checksums": release.sha256sums_sha256,
                   "judge": metadata, "endpoint": url, "runner_sha256": evaluation.sha256_lf(Path(judge.__file__))}
        minimum = evaluation.load_config(None)["match_min_overlap"]
        lock = nullcontext()
        if args.checkpoint:
            args.checkpoint.parent.mkdir(parents=True, exist_ok=True)
            lock = FileLock(str(args.checkpoint) + ".lock", timeout=0)
        with lock:
            with (args.checkpoint.open("a+b") if args.checkpoint else nullcontext()) as stream:
                completed = load_checkpoint(stream, binding, set(cases)) if stream else {}
                resumed = sum(ident in completed for ident in selected)
                jobs = case_jobs([cases[ident] for ident in selected if ident not in completed], gold, release, args.raw, minimum)
                for result in execute(jobs, backend, args.concurrency):
                    if stream:
                        append_line(stream, result)
                    completed[result["case_id"]] = result
            result = {"schema_version": "track_a_judge/1", "judge": metadata, "gold": gold_info,
                      "verdicts": [completed[ident] for ident in selected]}
            evaluation.validate_schema(result, evaluation.SCHEMA_JUDGE, "judge output")
            atomic_json(args.out, result)
        if args.release_stats:
            atomic_json(args.release_stats, release_scan(release, args.raw, args.sidecars))
        print(f"{args.backend}: {len(selected)} verdicts, {resumed} resumed, wrote {args.out}")
        return 0
    except (ValueError, RuntimeError, OSError, evaluation.InputError, KeyError) as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
