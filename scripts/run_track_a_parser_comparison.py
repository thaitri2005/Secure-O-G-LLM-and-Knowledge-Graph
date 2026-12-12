"""Compare raw TableFormer Accurate and cached Fast on the paired Track A cases."""
from __future__ import annotations

import argparse
from collections import defaultdict
from copy import deepcopy
import gzip
from importlib.metadata import version
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from graph_builder.corpus.catalog import Corpus, now
from graph_builder.corpus.k1_config import load_k1_config
from graph_builder.corpus.k1_export import export_k1
from graph_builder.corpus.process import output_directory, process_document
from graph_builder.corpus.store import file_sha256
from scripts import compare_k1_releases as comparison
from scripts.build_track_a_eval_release import CatalogState
from scripts.run_track_a_ablation import SPEC, export_cached, read_json, stage_configs, write_json
from scripts.run_track_a_component_ablation import OUT, PROFILE, configure_export_threads, evaluate

CACHED = {"demo_release": "data/interim/k1-demo-corpus", "local_not_in_demo": "data/interim/k1-eval-corpus"}
ACCURATE = OUT / "accurate-corpus"
ASSETS = OUT / "docling-assets"
LOCAL_RULES = ROOT / "data/interim/k1-eval/local-non-demo-v3"


def convert_one(root: Path, doc_id: str, models: Path, receipt: Path) -> None:
    import psutil

    from graph_builder.corpus.ocr_engines import engine_fingerprint

    state = CatalogState(root, models)
    corpus = state.corpus
    config = corpus.config
    document = next(d for d in corpus.documents() if d["doc_id"] == doc_id)
    ocr = engine_fingerprint(models, config["ocr"])
    started_at, started = now(), perf_counter()
    summary = process_document(str(root), document, config, state.fingerprint, ocr, str(models))
    elapsed = perf_counter() - started
    corpus.record_job(doc_id, state.fingerprint, "done", None, started_at, elapsed, summary)
    record = read_json(output_directory(corpus, doc_id, state.fingerprint) / "document.json")
    memory = psutil.Process().memory_info()
    write_json(receipt, {"doc_id": doc_id, "sha256": document["sha256"], "pages": record["page_count"],
                         "wall_seconds": elapsed, "wall_seconds_per_page": elapsed / record["page_count"],
                         "segments": record["processing"]["segments"], "peak_working_set_bytes": getattr(memory, "peak_wset", None),
                         "ending_rss_bytes": memory.rss, "docling_version": version("docling")})


def prepare(source: Corpus, root: Path, raw: Path, mode: str) -> Corpus:
    config = deepcopy(source.config)
    config["table_mode"] = mode
    corpus = Corpus(root) if (root / "catalog.sqlite").is_file() else Corpus.create(root, config)
    if corpus.config != config:
        raise ValueError(f"{root} differs from the requested conversion configuration")
    registered = {doc["doc_id"]: doc["sha256"] for doc in corpus.documents()}
    for doc in source.documents():
        doc_id, sha = doc["doc_id"], doc["sha256"]
        if doc_id in registered:
            if registered[doc_id] != sha:
                raise ValueError(f"Registered PDF differs for {doc_id}")
            continue
        pdf = raw / doc["original_name"]
        if file_sha256(pdf) != sha:
            raise ValueError(f"Raw PDF differs from the Fast cache for {doc_id}")
        status, _ = corpus.add_file(pdf, title=doc["title"], doc_id=doc_id, source=doc["source"],
                                    license_id=doc["license_id"], license_url=doc["license_url"])
        if status != "added":
            raise RuntimeError(f"Could not register {doc_id}: {status}")
    return corpus


def cache_timings(source: Corpus, models: Path) -> list[dict]:
    state = CatalogState(source.root, models)
    rows = []
    for doc in source.documents():
        record = read_json(output_directory(source, doc["doc_id"], state.fingerprint) / "document.json")
        processing = record["processing"]
        rows.append({"doc_id": doc["doc_id"], "pages": record["page_count"], "cached_processing_seconds": processing["seconds"],
                     "cached_processing_seconds_per_page": processing["seconds"] / record["page_count"],
                     "segments": processing["segments"]})
    return rows


def compare(gold: dict, reports: dict[str, dict]) -> dict:
    human = [c for c in gold["cases"] if c["verification_status"] == "human_verified"]
    indexed = {name: {case["case_id"]: case for case in report["cases"]} for name, report in reports.items()}
    result = {"verification_counts": {label: sum(c["verification_status"] == label for c in gold["cases"])
                                       for label in ("human_verified", "silver_reference")}, "groups": {}, "cases": []}
    for case in human:
        ident = case["case_id"]
        group = "demo_release" if gold["sources"][case["source_key"]].get("in_demo_release") else "local_not_in_demo"
        rows = {name: cases[ident] for name, cases in indexed.items()}
        result["cases"].append({"case_id": ident, "group": group, "kind": case["kind"], "results": rows})
    for group in CACHED:
        cases = [case for case in result["cases"] if case["group"] == group]
        paired = [case for case in cases if all(row["counted"] and row["status"] == "EVALUATED"
                                                for row in case["results"].values())]
        metrics = {}
        for name in reports:
            totals = defaultdict(lambda: [0, 0])
            for case in paired:
                row = case["results"][name]
                values = row["metrics"]
                if case["kind"] == "table_grid":
                    for key, rate in (("numeric_exact", values["numeric"]["exact"]), ("header", values["header_alignment"]),
                                      ("row_drop", values["record_drop"]),
                                      ("dimension_exact", {"numerator": int(values["dimension"]["exact"]), "denominator": 1})):
                        totals[key][0] += rate["numerator"]
                        totals[key][1] += rate["denominator"]
                elif case["kind"] == "keyed_cells":
                    totals["keyed_exact"][0] += values["exact"]["numerator"]
                    totals["keyed_exact"][1] += values["exact"]["denominator"]
            metrics[name] = dict(totals)
        result["groups"][group] = {"human_cases": len(cases), "paired_counted": len(paired), "scores": metrics}
    return result


def markdown(result: dict) -> str:
    metrics = ("numeric_exact", "dimension_exact", "header", "row_drop", "keyed_exact")
    lines = ["# TableFormer mode comparison", "", "Scores use the intersection of counted, evaluated human cases. "
             "Fast timings come from the existing cache and show historical processing wall time. Accurate timings "
             "measure fresh end-to-end document processing in this run with one isolated worker per PDF.", "",
             "| Source scope | Paired cases | Profile | Numeric exact | Dimension exact | Header | Rows dropped | Keyed exact | s/page |",
             "|---|---:|---|---:|---:|---:|---:|---:|---:|"]
    for group, row in result["groups"].items():
        for name, totals in row["scores"].items():
            rates = ["/".join(map(str, totals[key])) if key in totals else "—" for key in metrics]
            timing_key = {"raw_fast": "cached_processing_seconds", "raw_accurate": "wall_seconds"}.get(name)
            timings = result["timings"][group].get(name, [])
            time = f"{sum(t[timing_key] for t in timings) / sum(t['pages'] for t in timings):.3f}" if timings else "—"
            lines.append(f"| {group} | {row['paired_counted']}/{row['human_cases']} | {name} | " + " | ".join([*rates, time]) + " |")
    lines.extend(["", "[Document timings and case scores](summary.json)"])
    return "\n".join(lines) + "\n"


def time_k1_exports(spec: dict) -> int:
    """Time the rules layer on the local cache and reuse the measured cold demo export."""
    threads = configure_export_threads()
    scoped = dict(spec, corpus=CACHED["local_not_in_demo"])
    scoped.pop("legacy_chunks")
    target = OUT / "parser/full_rules_local"
    baseline = read_json(OUT / "components/full/cold_run.json")
    demo_pages = read_json(OUT / "components/full/validation.json")["counts"]["pages"]
    started = perf_counter()
    local = export_cached(scoped, load_k1_config(PROFILE), target)
    seconds = perf_counter() - started
    local_pages = local["pages"]
    demo_seconds = baseline["metrics"]["export_s"]
    result = {"demo_release": {"pages": demo_pages, "export_seconds": demo_seconds,
                               "seconds_per_page": demo_seconds / demo_pages, "threads": baseline["export_threads"]},
              "local_not_in_demo": {"pages": local_pages, "export_seconds": seconds, "seconds_per_page": seconds / local_pages,
                                    "threads": threads, "release_comparison": comparison.summary(comparison.compare(LOCAL_RULES, target))}}
    write_json(OUT / "parser/k1_timing.json", result)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, default=ASSETS)
    parser.add_argument("--demo-only", action="store_true", help="convert just the eight demo PDFs")
    parser.add_argument("--k1-timing-only", action="store_true", help="time cached export instead of running the parser comparison")
    parser.add_argument("--worker", nargs=3, metavar=("CORPUS", "DOC_ID", "RECEIPT"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    spec = read_json(SPEC)
    if args.k1_timing_only:
        return time_k1_exports(spec)
    models = ROOT / spec["models"]
    if args.worker:
        root, doc_id, receipt = args.worker
        convert_one(Path(root), doc_id, models, Path(receipt))
        return 0
    raw_config = stage_configs(spec, load_k1_config(ROOT / spec["base_config"]))["C0_raw_docling"]
    out = OUT / "parser"
    out.mkdir(parents=True, exist_ok=True)
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["DOCLING_ARTIFACTS_PATH"] = str(args.assets.resolve())
    if not args.assets.is_dir():
        raise ValueError(f"Docling model artifacts are missing: {args.assets}")
    inputs = {"artifacts": {path.relative_to(args.assets).as_posix(): file_sha256(path)
                            for path in sorted(args.assets.rglob("*")) if path.is_file()},
              "versions": {name: version(name) for name in ("docling", "docling-core", "docling-ibm-models", "torch")}}
    binding = out / "inputs.json"
    if binding.is_file() and read_json(binding) != inputs:
        raise ValueError(f"Saved conversion observations use a different runtime or weights: {binding}")
    write_json(binding, inputs)
    timing, releases = {}, defaultdict(dict)
    for group, location in CACHED.items():
        source = Corpus(ROOT / location)
        fast = out / "fast" / group
        scoped_spec = dict(spec, corpus=location)
        if group == "local_not_in_demo":
            scoped_spec.pop("legacy_chunks")
        export_cached(scoped_spec, raw_config, fast)
        releases["raw_fast"][group] = fast
        timing[group] = {"raw_fast": cache_timings(source, models)}
        if args.demo_only and group == "local_not_in_demo":
            continue
        print(f"Converting {group} with TableFormer Accurate", flush=True)
        corpus = prepare(source, ACCURATE / group, ROOT / spec["raw"], "accurate")
        state = CatalogState(corpus.root, models)
        receipts = out / "timings" / group
        receipts.mkdir(parents=True, exist_ok=True)
        timing[group]["raw_accurate"] = []
        for doc in sorted(corpus.documents(), key=lambda item: (item["pages"], item["doc_id"])):
            doc_id = doc["doc_id"]
            receipt = receipts / f"{doc_id}.json"
            print(f"  {doc_id} ({doc['pages']} pages)", flush=True)
            if not receipt.is_file():
                with receipt.with_suffix(".log").open("w", encoding="utf-8") as stream:
                    subprocess.run([sys.executable, __file__, "--worker", str(corpus.root), doc_id, str(receipt)],
                                   cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT, check=True)
            row = read_json(receipt)
            _, complete, reason = state.lookup(doc_id, doc["sha256"])
            artifact = output_directory(corpus, doc_id, state.fingerprint) / "docling.json.gz"
            if not complete or row["sha256"] != doc["sha256"]:
                raise ValueError(f"Saved conversion differs for {doc_id}: {reason}")
            with gzip.open(artifact, "rb") as stream:
                stream.read(1)
            timing[group]["raw_accurate"].append(row)
        releases["raw_accurate"][group] = Path(export_k1(corpus, "raw-accurate", models, raw_config)["export"])
    releases["fast_plus_rules"] = {"demo_release": OUT / "components/full/release", "local_not_in_demo": LOCAL_RULES}
    reports = {}
    for name, paths in releases.items():
        local = paths.get("local_not_in_demo")
        extra = ("--release", str(local)) if local else ()
        reports[name], _ = evaluate(spec, paths["demo_release"], out / name, additional=extra)
    summary = compare(read_json(ROOT / spec["gold"]), reports) | {"timings": timing}
    write_json(out / "summary.json", summary)
    (out / "summary.md").write_text(markdown(summary), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
