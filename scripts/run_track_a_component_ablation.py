"""Run one-at-a-time K1 component removals against the frozen demo-v3 profile."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from graph_builder.corpus import k1_validate
from graph_builder.corpus.k1_config import load_k1_config, validate_k1_config
from graph_builder.corpus.store import file_sha256
from scripts import compare_k1_releases as comparison
from scripts import evaluate_track_a_ingestion as evaluator
from scripts.run_track_a_ablation import (SPEC, display_path, downstream, export_cached,
                                          manifest_digest, read_json, score_totals, write_json)

OUT = ROOT / "data/interim/eval/defense-v1"
PROFILE = ROOT / "configs/corpus/candidates/k1_demo_v3.json"
GATES = ROOT / "configs/benchmarks/track_a_gates_v1.json"
METRICS = ("numeric_exact", "keyed_cells", "multipage_row_drop", "joins", "form_kv", "phrase_recall",
           "tables", "chunks", "forms", "events", "export_s")


def configure_export_threads() -> int:
    """Use a fixed CPU thread budget for geometry exports, including reader inference."""
    import cv2
    import onnxruntime as ort

    threads = int(os.environ.get("TRACK_A_DEFENSE_EXPORT_THREADS", "2"))
    if threads < 1:
        raise ValueError("TRACK_A_DEFENSE_EXPORT_THREADS must be positive")
    cv2.setNumThreads(threads)

    class BoundedSession(ort.InferenceSession):
        def __init__(self, path_or_bytes, sess_options=None, *args, **kwargs):
            options = sess_options if sess_options is not None else ort.SessionOptions()
            if not options.intra_op_num_threads:
                options.intra_op_num_threads = threads
            if not options.inter_op_num_threads:
                options.inter_op_num_threads = 1
            options.add_session_config_entry("session.intra_op.allow_spinning", "0")
            options.add_session_config_entry("session.inter_op.allow_spinning", "0")
            super().__init__(path_or_bytes, options, *args, **kwargs)

    ort.InferenceSession = BoundedSession
    return threads


class ReaderLayouts:
    """Reuse the reader's page-only inference across exports of immutable cached PDFs."""

    def __init__(self, path: Path, corpus: Path, threads: int):
        import pymupdf

        self.path = path
        self.results = {}
        self.hits = self.misses = 0
        infer = pymupdf._get_layout
        if infer is None:
            return
        binding = {"pymupdf": pymupdf.__version__, "layout": str(pymupdf.layout.version), "threads": threads}
        if path.is_file():
            saved = read_json(path)
            if saved["binding"] != binding:
                raise ValueError(f"Reader layout cache has a different runtime: {path}")
            self.results = saved["pages"]
        self.binding = binding
        store = (corpus / "store").resolve()

        def reuse(page, **kwargs):
            pdf = Path(page.parent.name) if page.parent.name else None
            if kwargs or pdf is None or not re.fullmatch(r"[0-9a-f]{64}", pdf.name) or pdf.parent.parent.parent != store:
                return infer(page, **kwargs)
            key = json.dumps([pdf.name, page.number, page.rotation, list(page.rect), list(page.cropbox),
                              list(page.mediabox)])
            if key not in self.results:
                self.misses += 1
                self.results[key] = json.loads(json.dumps(infer(page), default=lambda value: value.item()))
            else:
                self.hits += 1
            return deepcopy(self.results[key])

        pymupdf._get_layout = reuse

    def save(self) -> None:
        if self.results:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_json(self.path, {"binding": self.binding, "pages": self.results})


def variants(profile: dict, disabled_forms: dict) -> dict[str, dict]:
    changes = {
        "no_source_grids": ("recover_source_grids", False),
        "no_complex_grids": ("recover_complex_grids", False),
        "no_borderless_grids": ("recover_borderless_grids", False),
        "no_ops_summary": ("table_rules.operations_summary", None),
        "no_casing": ("table_rules.casing", None),
        "no_ruled_panels": ("table_rules.ruled_panels", None),
        "no_table_join": ("table_join", None),
        "no_financial_summary": ("financial_summary_recovery", False),
        "no_upright_activity": ("upright_activity_recovery", False),
        "no_forms_template": ("forms", disabled_forms),
        "no_form_blocks": ("form_blocks", None),
        "no_section_context": ("section_context", None),
        "no_report_context": ("report_context.document_types", []),
    }
    result = {"full": profile}
    for name, (path, value) in changes.items():
        config = deepcopy(profile)
        parent, dot, child = path.partition(".")
        section, key = (config[parent], child) if dot else (config, parent)
        if key not in section:
            raise ValueError(f"{path} is missing from the full profile")
        if value is None:
            del section[key]
        else:
            section[key] = deepcopy(value)
        result[name] = validate_k1_config(config)
    return result


def evaluate(spec: dict, release: Path, folder: Path, *, config: Path | None = None,
             additional: tuple[str, ...] = ()) -> tuple[dict, int]:
    folder.mkdir(parents=True, exist_ok=True)
    args = ["--gold", spec["gold"], "--release", display_path(release), "--raw", spec["raw"],
            "--gates", display_path(GATES), "--gates-out", display_path(folder / "gates.json"),
            "--out-json", display_path(folder / "evaluation.json"),
            "--out-md", display_path(folder / "evaluation.md"), "--quiet", *additional]
    if config is not None:
        args += ["--config", display_path(config)]
    code = evaluator.main(args)
    if code not in (0, 1):
        raise RuntimeError(f"Evaluator exited {code} for {release}")
    report = read_json(folder / "evaluation.json")
    if any(row["package_status"] != "valid" for row in report["releases"]):
        raise ValueError(f"K1 evaluation rejected a release in {folder}")
    return report, code


def gold_counts(report: dict, verification: str | None = None) -> dict:
    cases = [row for row in report["cases"] if row["counted"] and row["status"] == "EVALUATED"
             and (verification is None or row["verification_status"] == verification)]
    totals = score_totals({"cases": cases})
    result = {key: [totals.get(kind, {}).get(field, 0) for field in ("numerator", "denominator")]
              for key, kind in zip(("numeric_exact", "keyed_cells", "joins", "form_kv", "phrase_recall"),
                                   ("table_grid", "keyed_cells", "table_join", "form_kv", "page_phrases"))}
    rates = [row["metrics"]["record_drop"] for row in cases
             if row["kind"] == "table_grid" and row["stratum"] == "multipage_table"]
    result["multipage_row_drop"] = [sum(rate[field] for rate in rates) for field in ("numerator", "denominator")]
    return result


def compatibility(release: Path, folder: Path) -> int:
    with (folder / "graphrag_compat.txt").open("w", encoding="utf-8") as stream:
        result = subprocess.run([sys.executable, "scripts/check_k1_graphrag_compat.py", "--k1", display_path(release)],
                                cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode not in (0, 1):
        raise RuntimeError(f"Compatibility command exited {result.returncode} for {release}")
    return result.returncode


def delta_summary(rows: list[dict]) -> dict:
    base = rows[0]["metrics"]
    for row in rows:
        delta = {}
        for key, value in row["metrics"].items():
            reference = base[key]
            if isinstance(value, list):
                delta[key] = value[0] - reference[0] if value[1] == reference[1] else None
            else:
                delta[key] = value - reference
        row["delta"] = delta
    return {"baseline": rows[0]["id"], "runs": rows}


def markdown(summary: dict) -> str:
    rows = summary["runs"]
    headers = [key + (f" /{rows[0]['metrics'][key][1]}" if isinstance(rows[0]["metrics"][key], list) else "")
               for key in METRICS]
    lines = ["# Demo-v3 component ablation", "", "The full row shows absolute counts. Each other row shows variant "
             "minus full. A positive row-drop delta means more rows were lost. Export time includes K1 publication "
             "and its validation. Each row is a single export in run order.", "",
             "| Profile | " + " | ".join(headers) + " |", "|---|" + "---:|" * len(METRICS)]
    for row in rows:
        full = row["id"] == summary["baseline"]
        cells = []
        for key in METRICS:
            value = (row["metrics"] if full else row["delta"])[key]
            if isinstance(value, list):
                cells.append(str(value[0]))
            elif value is None:
                cells.append("n/a")
            else:
                cells.append(format(value, ("" if full else "+") + (".2f" if key == "export_s" else "d")))
        lines.append(f"| [{row['id']}]({row['id']}/evaluation.md) | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def side_effects(out: Path, runs: list[dict]) -> dict:
    base = out / "full"
    baseline = {case["case_id"]: case for case in read_json(base / "evaluation.json")["cases"]}
    groups = ("pages", "tables", "forms", "chunks", "parents")
    digests = {group: file_sha256(base / "release" / f"{group}.jsonl") for group in groups}
    result = {}
    for run in runs:
        folder = out / run["id"]
        cases = read_json(folder / "evaluation.json")["cases"]
        changed = {}
        for case in cases:
            ident = case["case_id"]
            before = baseline[ident]
            if case["counted"] and case["metrics"] != before["metrics"]:
                changed[ident] = {"defective_full": before["defective"], "defective_variant": case["defective"]}
        refs = Counter()
        for table in comparison.rows(folder / "release", "tables"):
            for part in table.get("parts", []):
                ref = part.get("source_ref") or ""
                if ref.startswith("textlayer:"):
                    refs[ref.split(":")[1]] += 1
        result[run["id"]] = {"record_files_byte_identical": {group: file_sha256(folder / "release" / f"{group}.jsonl") == digests[group]
                                                            for group in groups},
                             "scoring_case_changes": changed, "text_layer_table_parts_by_rule": dict(refs)}
    return result


def local_form_diagnostics(out: Path) -> dict:
    """Inventory added field occurrences without treating empty or duplicate values as gains."""
    full = {row["form_id"]: row for row in comparison.rows(out / "local_full/release", "forms")}
    removed = {row["form_id"]: row for row in comparison.rows(out / "local_no_form_blocks/release", "forms")}
    details = []
    for ident, form in full.items():
        before = removed[ident]
        if form == before:
            continue
        pairs = lambda fields: Counter((field["key"], field["value"]) for field in fields)
        old = pairs(before["fields"])
        added = pairs(form["fields"]) - old
        missing = old - pairs(form["fields"])
        details.append({"form_id": ident, "doc_id": form["doc_id"], "page": form["page"],
                        "full_fields": len(form["fields"]), "without_blocks_fields": len(before["fields"]),
                        "added": [{"key": key, "value": value, "count": count,
                                   "already_in_template": (key, value) in old}
                                  for (key, value), count in added.items()],
                        "removed": [{"key": key, "value": value, "count": count}
                                    for (key, value), count in missing.items()]})
    additions = [field for detail in details for field in detail["added"]]
    return {"changed_forms": len(details), "added_field_occurrences": sum(f["count"] for f in additions),
            "blank_added_occurrences": sum(f["count"] for f in additions if not f["value"].strip()),
            "duplicate_nonblank_occurrences": sum(f["count"] for f in additions if f["value"].strip() and f["already_in_template"]),
            "details": details}


def local_ablation(spec: dict, profile: dict, *, resume: bool, threads: int) -> int:
    """Score the three demo-silent switches on the cached local non-demo corpus."""
    spec = dict(spec, corpus="data/interim/k1-eval-corpus")
    spec.pop("legacy_chunks")
    out = OUT / "components_local"
    selected = variants(profile, read_json(SPEC)["disabled_forms"])
    names = ("full", "no_borderless_grids", "no_ruled_panels", "no_form_blocks")
    layouts = ReaderLayouts(out / "reader_layouts.json", ROOT / spec["corpus"], threads)
    records = []
    for name in names:
        folder = out / f"local_{name}"
        receipt = folder / "run.json"
        release = folder / "release"
        config = selected[name]
        if resume and receipt.is_file():
            row = read_json(receipt)
            if (read_json(release / "manifest.json")["config"]["k1"] != config
                    or row["release_sha256"] != manifest_digest(release)):
                raise ValueError(f"Local observation differs for {name}")
        else:
            print(f"Exporting local_{name}", flush=True)
            started = perf_counter()
            exported = export_cached(spec, config, release)
            seconds = perf_counter() - started
            layouts.save()
            write_json(folder / "export.json", exported)
            validation = k1_validate.summary(release)
            write_json(folder / "validation.json", validation)
            if validation["status"] != "pass":
                raise ValueError(f"Local K1 validation failed for {name}")
            # The evaluator assigns the first release to demo_release. Keep the demo first so local scope is preserved.
            report, code = evaluate(spec, OUT / "components/full/release", folder,
                                    additional=("--release", str(release)))
            local_cases = [case for case in report["cases"] if case["group"] == "local_not_in_demo"]
            grids = [case["metrics"]["record_drop"] for case in local_cases
                     if case["kind"] == "table_grid" and case["status"] == "EVALUATED" and case["counted"]]
            score = gold_counts({"cases": local_cases}, "human_verified")
            score["all_grid_row_drop"] = [sum(rate[key] for rate in grids) for key in ("numerator", "denominator")]
            manifest = read_json(release / "manifest.json")
            findings = [dict(finding, file_id=fid) for fid, entries in manifest.get("table_findings", {}).items()
                        for finding in entries]
            decisions = Counter((item["rule"], item.get("action") or item.get("reason") or "unspecified") for item in findings)
            row = {"id": f"local_{name}", "release_sha256": manifest_digest(release), "counts": manifest["counts"],
                   "metrics": score, "evaluation_exit": code, "export_seconds": seconds, "export_threads": threads,
                   "evaluated_human_cases": sum(case["status"] == "EVALUATED" for case in local_cases),
                   "findings": findings, "rule_decisions": {f"{rule}/{decision}": count for (rule, decision), count in sorted(decisions.items())},
                   "form_block_findings": exported.get("form_blocks", {}),
                   "file_sha256": {group: file_sha256(release / f"{group}.jsonl") for group in ("tables", "forms", "chunks", "parents")}}
            write_json(receipt, row)
        records.append(row)
    baseline = out / "local_full/release"
    for row in records:
        name = row["id"]
        changes = comparison.compare(baseline, out / name / "release")
        write_json(out / name / "comparison.json", changes)
        row["record_groups"] = comparison.summary(changes)["groups"]
        row["same_record_sha256"] = {group: digest == records[0]["file_sha256"][group] for group, digest in row["file_sha256"].items()}
    diagnostics = local_form_diagnostics(out)
    write_json(out / "diagnostics.json", diagnostics)
    summary = {"scope": "local_not_in_demo", "corpus": spec["corpus"], "runs": records,
               "form_field_diagnostics": diagnostics}
    write_json(out / "summary.json", summary)
    lines = ["# Local non-demo component ablation", "", "The frozen demo release is the first evaluator input, "
             "with the local variant second. Scores below are restricted to the local human cases.", "",
             "| Profile | Numeric exact | Rows dropped | Forms | Tables | Chunks | Tables/forms/chunks/parents SHA equal |",
             "|---|---:|---:|---:|---:|---:|---|"]
    for row in records:
        scores = ["/".join(map(str, row["metrics"][k])) for k in ("numeric_exact", "all_grid_row_drop")]
        counts = [str(row["counts"][key]) for key in ("forms", "tables", "chunks")]
        equality = "/".join(str(row["same_record_sha256"][key]) for key in ("tables", "forms", "chunks", "parents"))
        lines.append(f"| [{row['id']}]({row['id']}/evaluation.md) | " + " | ".join([*scores, *counts, equality]) + " |")
    lines.extend(["", "[SHA-256 digests, exact record diffs and recovery decisions](summary.json)"])
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", action="store_true", help="keep finished observations from an interrupted run")
    parser.add_argument("--reuse-reader-layout", action="store_true", help="time with precomputed reader layout inference")
    parser.add_argument("--cold-anchors", action="store_true", help="time only full, source-grids-off and complex-grids-off exports")
    parser.add_argument("--corpus", choices=("demo", "local"), default="demo", help="select the cached source scope")
    args = parser.parse_args()
    if args.cold_anchors and args.reuse_reader_layout:
        parser.error("--cold-anchors requires fresh reader inference")
    threads = configure_export_threads()
    spec = read_json(SPEC)
    out = OUT / "components"
    cache_file = OUT / "reader_layouts.json"
    layouts = ReaderLayouts(cache_file, ROOT / spec["corpus"], threads) if args.reuse_reader_layout else None
    profile = load_k1_config(PROFILE)
    if args.corpus == "local":
        return local_ablation(spec, profile, resume=args.resume, threads=threads)
    if layouts and not cache_file.is_file():
        print("Priming page layout inference", flush=True)
        export_cached(spec, profile, out / "full/release")
        layouts.save()
    rows = []
    for name, config in variants(profile, spec["disabled_forms"]).items():
        if args.cold_anchors and name not in ("full", "no_source_grids", "no_complex_grids"):
            continue
        folder = out / name
        receipt = folder / ("cold_run.json" if args.cold_anchors else "run.json")
        release = folder / "release"
        saved = read_json(receipt) if receipt.is_file() else {}
        if args.resume and saved and saved.get("reused_reader_layout", False) == bool(layouts):
            row = saved
            if (row["export_threads"] != threads or read_json(release / "manifest.json")["config"]["k1"] != config
                    or row["release_sha256"] != manifest_digest(release)):
                raise ValueError(f"Saved observation differs from {name}")
        else:
            if saved and not args.cold_anchors:
                write_json(folder / ("cold_run.json" if layouts else "warm_run.json"), saved)
            print(f"Exporting {name}", flush=True)
            hits, misses = (layouts.hits, layouts.misses) if layouts else (0, 0)
            started = perf_counter()
            exported = export_cached(spec, config, release)
            wall = perf_counter() - started
            write_json(folder / "export.json", exported)
            validation = k1_validate.summary(release)
            write_json(folder / "validation.json", validation)
            if validation["status"] != "pass":
                raise ValueError(f"Validation failed for {name}")
            report, code = evaluate(spec, release, folder)
            compat_code = compatibility(release, folder)
            track_b = downstream(release)
            metrics = gold_counts(report) | {key: track_b[key] for key in ("tables", "chunks", "forms", "events")}
            row = {"id": name, "metrics": metrics | {"export_s": wall}, "track_b": track_b,
                   "by_verification": {label: gold_counts(report, label) for label in ("human_verified", "silver_reference")},
                   "release_sha256": manifest_digest(release), "export_threads": threads,
                   "evaluation_exit": code, "compatibility_exit": compat_code}
            if layouts:
                row.update(reused_reader_layout=True, layout_cache_hits=layouts.hits - hits,
                           layout_cache_misses=layouts.misses - misses)
                layouts.save()
            write_json(receipt, row)
        rows.append(row)
    if args.cold_anchors:
        return 0
    summary = delta_summary(rows)
    summary["reused_reader_layout"] = bool(layouts)
    write_json(out / "summary.json", summary)
    write_json(out / "side_effects.json", side_effects(out, rows))
    incumbent = ROOT / "data/interim/ablation/demo-v3"
    if incumbent.is_dir():
        write_json(out / "baseline_comparison.json", comparison.compare(incumbent, out / "full/release"))
    (out / "summary.md").write_text(markdown(summary), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
