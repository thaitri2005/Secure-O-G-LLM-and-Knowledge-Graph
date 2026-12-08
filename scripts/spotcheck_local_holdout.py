"""Produce a self-contained comparison of the frozen local holdout runs."""
from __future__ import annotations

import argparse
from html import escape
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from graph_builder.corpus import eval_gold
from scripts.run_track_a_ablation import case_score
from scripts.spotcheck_track_a_ablation import annotated_parts, crop_pdf, evidence_box, matched_records

OUT = ROOT / "data/interim/eval/local-non-demo"


def outcome(row: dict) -> str:
    if row["status"] != "EVALUATED":
        return "NOT EVALUATED"
    if not row["defective"]:
        return "PASS"
    return "PARTIAL" if case_score(row)[0] else "FAIL"


def describe(row: dict) -> str:
    status = outcome(row)
    if row["status"] != "EVALUATED":
        return f"{status} · {row['reason']}"
    hits, total = case_score(row)
    details = [f"{hits}/{total} exact"]
    if row["reason"]:
        details.append(row["reason"])
    metrics = row["metrics"]
    if status in {"FAIL", "PARTIAL"} and row["kind"] == "table_grid":
        dimension = metrics["dimension"]
        if not dimension["exact"] and metrics.get("found"):
            actual, expected = ("×".join(map(str, dimension[key])) for key in ("pred", "gold"))
            details.append(f"grid {actual} vs {expected}")
        header = metrics["header_alignment"]
        if header["numerator"] < header["denominator"]:
            details.append(f"{header['numerator']}/{header['denominator']} headers exact")
        drop = metrics["record_drop"]
        if drop["numerator"]:
            details.append(f"{drop['numerator']}/{drop['denominator']} rows dropped")
    return f"{status} · " + ", ".join(details)


def wanted_cases(gold: dict, build: dict) -> list[dict]:
    selected = {item["source_sha256"] for item in build["documents"]}
    return [case for case in gold["cases"] if gold["sources"][case["source_key"]]["sha256"] in selected]


def markdown_grid(grid: list[list[str]]) -> str:
    def line(row):
        return "| " + " | ".join(str(cell).replace("\n", " ").replace("|", "\\|") for cell in row) + " |"
    return "\n".join((line(grid[0]), line(["---"] * len(grid[0])), *(line(row) for row in grid[1:]))) if grid else ""


def record_text(release: eval_gold.Release, case: dict, result: dict, digest: str, tables: list, forms: list) -> str:
    parts = [describe(result)]
    for record in tables:
        parts.append(record["table_id"] + "\n" + markdown_grid(record["grid"]))
    for record in forms:
        parts.append(record["form_id"] + "\n" + "\n".join(f"{f['key']} {f.get('value', '')}" for f in record["fields"]))
    source = release.by_sha.get(digest)
    if source and not (tables or forms):
        for page in case["page_numbers"]:
            chunks = release.chunks_on[source["file_id"], page]
            if chunks:
                parts.append(f"Page {page} · K1 chunks\n" + "\n\n".join(chunk["text"] for chunk in chunks[:3]))
    return "\n\n".join(parts)


def render(out: Path, gold_path: Path, raw: Path, release_paths: list[Path]) -> None:
    gold = eval_gold.load_gold(gold_path)
    build = json.loads((out / "build_v2.json").read_bytes())
    builds = {row["source_sha256"]: row for row in build["documents"]}
    cases = wanted_cases(gold, build)
    refs = eval_gold.References({case["case_id"]: case for case in cases})
    releases = [eval_gold.Release(path, str(path)) for path in release_paths]
    reports = [json.loads((out / f"report_{name}.json").read_bytes()) for name in ("v2", "v3")]
    observed = [{row["case_id"]: row for row in report["cases"]} for report in reports]
    tables = [({row["table_id"]: row for row in release.tables}, {row["form_id"]: row for row in release.forms})
              for release in releases]
    rows = []
    cards = []
    passing = 0
    verified = set()
    for case in cases:
        ident = case["case_id"]
        source = gold["sources"][case["source_key"]]
        digest = source["sha256"]
        results = [report[ident] for report in observed]
        states = [outcome(row) for row in results]
        rows.append(f"<tr><td>{escape(ident)}</td><td>{escape(case['kind'])}</td>"
                    + "".join(f"<td>{escape(describe(row))}</td>" for row in results) + "</tr>")
        if all(state == "PASS" for state in states):
            if passing == 5:
                continue
            passing += 1
        pdf = raw / builds[digest]["pdf_name"]
        if digest not in verified:
            if eval_gold.sha256_file(pdf) != digest:
                raise ValueError(f"holdout PDF hash changed: {pdf.name}")
            verified.add(digest)
        matches = [matched_records(row, *groups) for row, groups in zip(results, tables)]
        reference, reason = refs.truth(case)
        grid = (reference or {}).get("grid")
        reference_text = markdown_grid(grid) if grid else json.dumps(reference, ensure_ascii=False, indent=2) if reference else str(reason)
        images = []
        parts = annotated_parts(case)
        records = [record for found, _ in matches for record in found]
        forms = [record for _, found in matches for record in found]
        for page in case["page_numbers"]:
            box = parts.get(page) or evidence_box(case, page, records, forms)
            image = crop_pdf(pdf, page, box)
            images.append(f'<figure><img loading="lazy" alt="Upright source page {page}" src="{image}">'
                          f"<figcaption>PDF page {page}</figcaption></figure>")
        configs = [f"<section><h4>{name}</h4><pre>{escape(record_text(release, case, result, digest, *match))}</pre></section>"
                   for name, release, result, match in zip(("v2", "v3"), releases, results, matches)]
        cards.append(f"<article><h3>{escape(ident)}</h3><p>{escape(pdf.name)}</p>"
                     f'<div class="grid">{"".join(images)}</div><div class="grid">{"".join(configs)}</div>'
                     f"<details><summary>Gold reference</summary><pre>{escape(reference_text)}</pre></details></article>")
    conversions = []
    for row in build["documents"]:
        cells = (row["source_key"], row["pdf_name"], row["status"], row.get("pages"), row.get("conversion_seconds"),
                 row.get("error_detail"))
        conversions.append("<tr>" + "".join(f"<td>{escape(str(item) if item is not None else '—')}</td>" for item in cells) + "</tr>")
    external = [case for case in gold["cases"] if case["case_id"].startswith(("oc-e53-", "oc-e56-"))
                and not gold["sources"][case["source_key"]].get("local_pdf")]
    out.mkdir(parents=True, exist_ok=True)
    report = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Track A local holdout</title>
<style>
body{max-width:78rem;margin:2rem auto;padding:0 1rem;color:#172e32;background:#edf2f1;font:16px/1.5 system-ui}
table{border-collapse:collapse;width:100%;background:white}th,td{border:1px solid #c6d4d1;padding:.45rem;text-align:left}
article{padding:1rem;background:white;border:1px solid #c6d4d1;margin:1.5rem 0;border-radius:.5rem}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,25rem),1fr));gap:1rem}.grid section{min-width:0}
figure{margin:0}img{display:block;max-width:100%;height:auto;border:1px solid #c6d4d1}
pre{padding:.75rem;background:#eef4f2;max-height:22rem;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere}
</style>
<h1>Track A local holdout</h1>
<p>Both K1 profiles use the same cached conversions. Scores measure agreement with the current silver references.</p>
<h2>Conversion manifest</h2><table><thead><tr><th>Source</th><th>PDF</th><th>Status</th><th>Pages</th>
<th>Conversion seconds</th><th>Details</th></tr></thead><tbody>"""
    report += "".join(conversions) + "</tbody></table>"
    report += "<h2>All local holdout cases</h2><table><thead><tr><th>Case</th><th>Kind</th><th>v2</th><th>v3</th></tr></thead><tbody>"
    report += "".join(rows) + "</tbody></table>"
    report += "<h2>External scan cases</h2><p>The following cases are <code>not_in_raw</code>. The gold inventory lists "
    report += "no local source PDF for them. They are outside both releases and have no extraction score.</p><ul>"
    report += "".join(f"<li>{escape(case['case_id'])}</li>" for case in external) + "</ul>"
    report += "<h2>Source evidence and extractions</h2>" + "".join(cards) + "</html>\n"
    (out / "spotcheck_unseen.html").write_text(report, encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=OUT)
    parser.add_argument("--gold", type=Path, default=ROOT / "configs/benchmarks/track_a_gold_v1.json")
    parser.add_argument("--raw", type=Path, default=ROOT / "data/raw")
    parser.add_argument("--v2", type=Path, default=ROOT / "data/interim/k1-eval/local-non-demo-v2")
    parser.add_argument("--v3", type=Path, default=ROOT / "data/interim/k1-eval/local-non-demo-v3")
    args = parser.parse_args(argv)
    render(args.out_dir, args.gold, args.raw, [args.v2, args.v3])
    print(f"wrote {args.out_dir / 'spotcheck_unseen.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
