"""Build, validate and compare the opt-in demo-v3 release using cached conversions."""
from __future__ import annotations

import argparse
from html import escape
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from graph_builder.corpus import eval_gold, k1_validate
from graph_builder.corpus.catalog import Corpus
from graph_builder.corpus.k1_config import load_k1_config
from graph_builder.corpus.sidecars import verify_sidecars, write_sidecars
from scripts import evaluate_track_a_ingestion, run_track_a_ablation as ablation
from scripts.spotcheck_track_a_ablation import annotated_parts, crop_pdf, evidence_box, matched_records, prediction

CONFIG = ROOT / "configs/corpus/candidates/k1_demo_v3.json"
CANDIDATE = ablation.RELEASES / "demo-v3"
BASELINE = ROOT / "data/interim/k1/demo-v2"
SIDECARS = ROOT / "data/interim/qa/demo-v3"
OUTPUT = ROOT / "data/interim/eval/demo-v3"


def command(*args: str) -> int:
    return subprocess.run([sys.executable, *args], cwd=ROOT).returncode


def evaluate(spec: dict, release: Path, sidecars: Path, ledger: Path, stem: Path) -> tuple[dict, int]:
    code = evaluate_track_a_ingestion.main(["--gold", spec["gold"], "--release", ablation.display_path(release),
                                           "--raw", spec["raw"], "--qa-ledger", str(ledger),
                                           "--sidecars", str(sidecars), "--gates", "configs/benchmarks/track_a_gates_v1.json",
                                           "--out-json", str(stem.with_suffix(".json")),
                                           "--out-md", str(stem.with_suffix(".md")), "--quiet"])
    if code not in (0, 1):
        raise RuntimeError(f"Track A evaluation exited {code} for {release.name}")
    return ablation.read_json(stem.with_suffix(".json")), code


def compare_cases(before: dict, after: dict) -> dict:
    base = {row["case_id"]: row for row in before["cases"] if row["counted"] and row["status"] == "EVALUATED"}
    candidate = {row["case_id"]: row for row in after["cases"] if row["counted"] and row["status"] == "EVALUATED"}
    regressions = sorted(ident for ident, row in base.items() if ident not in candidate
                         or (not row["defective"] and candidate[ident]["defective"])
                         or (not row["defective"] and ablation.case_score(row) != ablation.case_score(candidate[ident])))
    changes = {}
    for ident in sorted(base.keys() & candidate.keys()):
        a, b = base[ident], candidate[ident]
        if (a["metrics"], a["flagged_review"]) != (b["metrics"], b["flagged_review"]):
            changes[ident] = {"kind": a["kind"], "baseline": a["metrics"], "candidate": b["metrics"],
                              "review_baseline": a["flagged_review"], "review_candidate": b["flagged_review"]}
    return {"previously_passing": sum(not row["defective"] for row in base.values()),
            "regressions": regressions, "case_changes": changes}


def markdown(comparison: dict) -> str:
    lines = ["# Demo-v3 candidate comparison", "",
             f"{comparison['previously_passing']} previously passing counted cases. "
             f"{len(comparison['regressions'])} regressions.",
             "", "The financial summary carries body column separators through its unsegmented header and totals. "
             "The candidate reconstructs those columns from the body rulings and uses printed numeric rows to verify the grid.",
             "", "The rotated activity report had incompatible cached table fragments. The candidate reads the upright source, "
             "matches stable columns and printed continuation counters, and attaches the final description fragment to its row.",
             "", "| Gold check | Demo-v2 | Demo-v3 |", "|---|---:|---:|"]
    for name, value in comparison["gold_baseline"].items():
        candidate = comparison["gold_candidate"][name]
        lines.append(f"| {name} | {value['numerator']}/{value['denominator']} | "
                     f"{candidate['numerator']}/{candidate['denominator']} |")
    for name, baseline, candidate in (
        ("Track B", comparison["track_b_baseline"], comparison["track_b_candidate"]),
        ("Record drops", comparison["drops_baseline"], comparison["drops_candidate"]),
    ):
        lines.extend(["", f"## {name}", "", "| Measure | Demo-v2 | Demo-v3 |", "|---|---:|---:|"])
        for key, value in baseline.items():
            if isinstance(value, (int, float)):
                lines.append(f"| {key} | {value} | {candidate[key]} |")
    lines.extend(["", "## Review routing", "",
                  "| Release and signals | Defects with review flags | Defects scoped |",
                  "|---|---:|---:|"])
    for key, label in (("triage_baseline", "Demo-v2"), ("triage_baseline_guarded", "Demo-v2 with source-grid guard"),
                       ("triage_candidate", "Demo-v3")):
        result = comparison[key]["all"]
        lines.append(f"| {label} | {result['TP']} | {result['TP'] + result['FN']} |")
    lines.extend(["", "## Gates", "", "| Gate | Demo-v2 | Demo-v3 |", "|---|---|---|"])
    for ident, item in comparison["gates"].items():
        a, b = item["baseline"], item["candidate"]
        lines.append(f"| {ident} | {a['status']} ({a.get('value')}) | {b['status']} ({b.get('value')}) |")
    lines.extend(["", "[Case and gate differences](comparison.json) · [Visual spot-check](spotcheck_v2_vs_v3.html)"])
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-only", action="store_true", help="reuse an existing candidate export")
    args = parser.parse_args(argv)
    spec = ablation.read_json(ablation.SPEC)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    corpus_path = ROOT / spec["corpus"]
    if not args.report_only:
        started = perf_counter()
        result = ablation.export_cached(spec, load_k1_config(CONFIG), CANDIDATE, SIDECARS)
        import psutil

        memory = psutil.Process().memory_info()
        ablation.write_json(OUTPUT / "export_timing.json", {"seconds": perf_counter() - started, "pages": result["pages"],
                                                           "peak_working_set_bytes": getattr(memory, "peak_wset", None),
                                                           "release": result["release"]})
    if ablation.read_json(CANDIDATE / "manifest.json")["config"]["k1"] != load_k1_config(CONFIG):
        raise ValueError("candidate release does not match the registered configuration")
    validation = k1_validate.summary(CANDIDATE)
    ablation.write_json(OUTPUT / "validation.json", validation)
    print(f"K1 validation: {validation['status']}, errors {len(validation['errors'])}")
    if validation["status"] != "pass":
        return 1
    corpus = Corpus(corpus_path)
    guarded = OUTPUT / "baseline-sidecars"
    write_sidecars(release=BASELINE, out=guarded, corpus=corpus, path="standalone")
    print("Sidecars demo-v2: pass")
    valid, reason, manifest = verify_sidecars(CANDIDATE, SIDECARS)
    if not valid or "template_decisions.json" not in manifest["files"]:
        raise ValueError(f"demo-v3 export sidecars are incomplete ({reason}); run without --report-only")
    print("Sidecars demo-v3: pass")
    qa_baseline = BASELINE.parent.parent / "qa/demo-v2"
    qa_code = command("-m", "graph_builder.corpus", "qa", str(corpus_path), "--release", str(CANDIDATE),
                      "--out", str(SIDECARS), "--fidelity", "--annotations")
    compat_code = command("scripts/check_k1_graphrag_compat.py", "--k1", str(CANDIDATE), "--expect-events", "161")
    before, before_code = evaluate(spec, BASELINE, qa_baseline, qa_baseline / "qa-ledger.json", OUTPUT / "baseline")
    before_guarded, guarded_code = evaluate(spec, BASELINE, guarded, qa_baseline / "qa-ledger.json",
                                            OUTPUT / "baseline_guarded")
    after, after_code = evaluate(spec, CANDIDATE, SIDECARS, SIDECARS / "qa-ledger.json", OUTPUT / "report")
    old_id = before["releases"][0]["identity"][:12]
    new_id = after["releases"][0]["identity"][:12]
    old_gates = {row["id"]: row for row in before["gates"]}
    comparison = compare_cases(before, after)
    comparison.update(gold_baseline=ablation.score_totals(before), gold_candidate=ablation.score_totals(after),
                      drops_baseline=before["completeness"][old_id]["gold_record_drops"],
                      drops_baseline_guarded=before_guarded["completeness"][old_id]["gold_record_drops"],
                      drops_candidate=after["completeness"][new_id]["gold_record_drops"],
                      track_b_baseline=ablation.downstream(BASELINE), track_b_candidate=ablation.downstream(CANDIDATE),
                      gates={row["id"]: {"baseline": old_gates[row["id"]], "candidate": row} for row in after["gates"]},
                      triage_baseline=before["triage"], triage_baseline_guarded=before_guarded["triage"],
                      triage_candidate=after["triage"], exit_codes={"baseline_eval": before_code,
                      "guarded_baseline_eval": guarded_code, "candidate_eval": after_code,
                      "qa": qa_code, "graphrag_compat": compat_code})
    ablation.write_json(OUTPUT / "comparison.json", comparison)
    (OUTPUT / "comparison.md").write_text(markdown(comparison), encoding="utf-8")
    render_comparison(spec, before, after, OUTPUT / "spotcheck_v2_vs_v3.html")
    print(json.dumps(comparison["exit_codes"], sort_keys=True))
    print(f"Previously passing cases: {comparison['previously_passing']}, regressions: {len(comparison['regressions'])}")
    return int(bool(after_code or qa_code or compat_code or comparison["regressions"]))


def render_comparison(spec, before, after, out: Path) -> None:
    focus = ("tl-ak3-appx-28-p1-afe-table", "an-forge68-activity-detail")
    remaining = [row["case_id"] for row in after["cases"] if row["counted"] and row["defective"]
                 and row["case_id"] not in focus]
    manifest = ablation.read_json(ROOT / spec["gold"])
    cases = {row["case_id"]: row for row in manifest["cases"]}
    releases = [eval_gold.Release(path, path.name) for path in (BASELINE, CANDIDATE)]
    measured = [{row["case_id"]: row for row in report["cases"]} for report in (before, after)]
    maps = [({row["table_id"]: row for row in release.tables}, {row["form_id"]: row for row in release.forms})
            for release in releases]
    sections = []
    verified = set()
    for heading, selections in (("Candidate repair cases", focus), ("Remaining issues", remaining)):
        sections.append(f"<h2>{heading}</h2>")
        for ident in selections:
            case = cases[ident]
            source_sha = manifest["sources"][case["source_key"]]["sha256"]
            source = releases[-1].by_sha[source_sha]
            fid = source["file_id"]
            pdf = ROOT / spec["raw"] / source["original_name"]
            if source_sha not in verified:
                if eval_gold.sha256_file(pdf) != source_sha:
                    raise ValueError(f"source PDF changed: {pdf.name}")
                verified.add(source_sha)
            panels = []
            records = []
            for release, report, mapping in zip(releases, measured, maps):
                outcome = report[ident]
                tables, forms = matched_records(outcome, *mapping)
                records.extend(tables)
                fragments = {}
                if case["kind"] in ("table_grid", "keyed_cells") and not tables and len(case["page_numbers"]) > 1:
                    fragments = {row["table_id"]: row for page in case["page_numbers"]
                                 for row in release.tables_on.get((fid, page), [])}
                details = []
                for table in tables + list(fragments.values()):
                    grid = "".join("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in row) + "</tr>"
                                   for row in table["grid"])
                    details.append(f"<details><summary>{escape(table['table_id'])} · "
                                   f"{table['num_rows']} × {table['num_cols']}</summary><table>{grid}</table></details>")
                panels.append(f"<section><h4>{release.given}</h4><pre>{prediction(outcome, tables, forms)}</pre>"
                              + "".join(details) + "</section>")
            parts = annotated_parts(case)
            images = []
            for page in case["page_numbers"]:
                box = parts.get(page) or evidence_box(case, page, records, [])
                image = crop_pdf(pdf, page, box)
                images.append(f'<figure><img loading="lazy" src="{image}" alt="Upright PDF page {page} crop">'
                              f"<figcaption>PDF page {page}</figcaption></figure>")
            sections.append(f"<article><h3>{escape(ident)}</h3><p>{escape(pdf.name)}</p>"
                            f'<div class="comparison">{"".join(panels)}</div>'
                            f'<div class="crops">{"".join(images)}</div></article>')
    out.write_text("""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Demo-v2 and demo-v3 extraction spot-check</title>
<style>
body{max-width:78rem;margin:1.5rem auto;padding:0 1rem;background:#edf2f1;color:#1e3339;font:16px/1.5 system-ui}
article{background:white;border:1px solid #c8d6d3;padding:1rem;margin:1rem 0 2rem;border-radius:.5rem}
.comparison,.crops{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,24rem),1fr));gap:1rem}
.comparison section{min-width:0} pre,details{padding:.8rem;background:#f3f5f6;white-space:pre-wrap;overflow-wrap:anywhere}
pre{max-height:16rem;overflow:auto} details{margin:.5rem 0;overflow:auto} summary{cursor:pointer}
table{border-collapse:collapse;font-size:.83rem} td{border:1px solid #c8d6d3;padding:.3rem;min-width:2rem}
figure{margin:0} img{display:block;max-width:100%;height:auto;border:1px solid #c8d6d3}
</style>
<h1>Demo-v2 and demo-v3 extraction spot-check</h1>
<p>Compare the extracted records with the original upright crops. Expand any table ID to inspect the full grid.</p>
""" + "\n".join(sections) + "\n</html>\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    raise SystemExit(main())
