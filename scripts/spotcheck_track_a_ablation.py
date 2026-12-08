"""Render offline PDF evidence and K1 predictions for the ablation report."""
from __future__ import annotations

from base64 import b64encode
from collections import defaultdict
from html import escape
from io import BytesIO
from pathlib import Path

import pypdfium2

from graph_builder.corpus.eval_gold import table_box
from graph_builder.corpus.orientation import rotate_bbox
from graph_builder.corpus.store import file_sha256
from graph_builder.corpus.text_layer import physical_box, source_page, union
from scripts.compare_k1_releases import rows
from scripts.run_track_a_ablation import ROOT, SCORE_COLUMNS, case_score, read_json


def select_cases(before: dict, after: dict) -> tuple[list[str], list[str]]:
    first = {case["case_id"]: case for case in before["cases"] if case["status"] == "EVALUATED"}
    wins = defaultdict(list)
    failures = []
    for case in after["cases"]:
        ident = case["case_id"]
        if not case["counted"] or ident not in first or case["status"] != "EVALUATED":
            continue
        old, old_total = case_score(first[ident])
        new, new_total = case_score(case)
        if old_total and new_total and new / new_total > old / old_total:
            wins[case["kind"]].append((new / new_total - old / old_total, ident))
        if case["defective"]:
            priority = ident in {"tl-ak3-appx-28-p1-afe-table", "an-forge68-activity-detail"}
            failures.append((priority, 1 - new / new_total if new_total else 0, ident))
    ranked = [sorted(group, reverse=True) for group in wins.values()]
    winners = [ident for _, ident in sorted((group[0] for group in ranked), reverse=True)]
    winners += [ident for _, ident in sorted((item for group in ranked for item in group[1:]), reverse=True)]
    return winners[:5], [ident for _, _, ident in sorted(failures, reverse=True)[:3]]


def crop_pdf(pdf: Path, number: int, box: list[float] | None) -> str:
    layer = source_page(pdf, number, upright=True)
    turn = layer["upright_turn"]
    with pypdfium2.PdfDocument(pdf) as document:
        page = document[number - 1]
        try:
            width, height = page.get_size()
            box = rotate_bbox(box or [0, 0, width, height], width, height, turn)
            if turn in (90, 270):
                width, height = height, width
            left, top, right, bottom = box
            crop = (max(0, left - 8), max(0, height - bottom - 8), max(0, width - right - 8), max(0, top - 8))
            bitmap = page.render(scale=2, rotation=turn, crop=crop)
            try:
                stream = BytesIO()
                bitmap.to_pil().convert("RGB").save(stream, format="PNG", optimize=True)
            finally:
                bitmap.close()
        finally:
            page.close()
    return "data:image/png;base64," + b64encode(stream.getvalue()).decode("ascii")


def annotated_parts(case: dict) -> dict:
    source = case["source"]
    path = ROOT / source["file"]
    if len(case["page_numbers"]) > 1 and path.name == "continued_tables.json" and source.get("entry"):
        entry = next(row for row in read_json(path) if row["id"] == source["entry"])
        return {part["page"]: part["bbox"] for part in entry["parts"]}
    return {}


def phrase_box(pdf: Path, page: int, phrases: list[str]) -> list[float] | None:
    layer = source_page(pdf, page, upright=True)
    lines = defaultdict(list)
    for word in layer["words"]:
        lines[word["row"]].append(word)
    boxes = []
    for words in lines.values():
        text = " ".join(word["text"] for word in words)
        if any(phrase in text for phrase in phrases):
            boxes.extend(word["bbox"] for word in words)
    return physical_box(union(boxes), layer)


def evidence_box(case: dict, page: int, tables: list[dict], forms: list[dict]) -> list[float] | None:
    if page == case["page_numbers"][0] and case.get("bbox"):
        return case["bbox"]
    for part in (case.get("ground_truth") or {}).get("parts", []):
        if part["page"] == page and part.get("bbox"):
            return part["bbox"]
    boxes = [table_box(table, page) for table in tables]
    boxes.extend(field[key] for form in forms if form["page"] == page for field in form["fields"]
                 for key in ("key_bbox", "value_bbox") if field.get(key))
    return union([box for box in boxes if box])


def matched_records(case: dict, tables: dict, forms: dict) -> tuple[list[dict], list[dict]]:
    match = case["matched"]
    table_ids = {match.get("table_id"), *(match.get("table_ids") or [])}
    form_ids = set(match.get("form_ids") or [])
    return [tables[i] for i in sorted(table_ids - {None}) if i in tables], [forms[i] for i in sorted(form_ids) if i in forms]


def prediction(case: dict, tables: list[dict], forms: list[dict]) -> str:
    scores = case["metrics"]
    hits, total = case_score(case)
    lines = [f"{hits}/{total} {SCORE_COLUMNS[case['kind']][0]}"]
    if case["reason"]:
        lines.append(case["reason"])
    if case["kind"] == "table_join":
        lines.append(f"Expected {scores['expected']}, predicted {scores['predicted']}.")
    if case["kind"] == "table_grid":
        lines.append(f"Table found: {'yes' if scores['found'] else 'no'}.")
    for table in tables[:3]:
        lines.append(f"{table['table_id']} | pages {', '.join(map(str, table['pages']))}")
        lines.extend("  ".join(map(str, row)) for row in table["grid"][:6])
    for form in forms:
        lines.append(f"{form['form_id']} | page {form['page']}")
        fields = form["fields"]
        cost = [field for field in fields if any(word in field["key"].casefold() for word in ("afe", "cost", "actual"))]
        lines.extend(f"{field['key']} {field.get('value', '')}" for field in (cost or fields)[:8])
    errors = scores.get("numeric", {}).get("non_exact") or scores.get("missing") or []
    if case["kind"] == "keyed_cells":
        errors = [cell for cell in scores["cells"] if cell["outcome"] not in ("exact", "masked_ok")]
    if errors:
        lines.append("Sample scorer differences:")
        lines.extend(str(error) for error in errors[:3])
    return escape("\n".join(lines))


def render_spotcheck(spec: dict, stages: list[dict], reports: dict, output: Path) -> None:
    endpoints = (stages[0], stages[-1])
    start, end = (reports[stage["id"]] for stage in endpoints)
    wins, failures = select_cases(start, end)
    if len(wins) != 5:
        raise ValueError(f"expected five measurable C0-to-C4 wins, found {len(wins)}")
    gold = read_json(ROOT / spec["gold"])
    annotations = {case["case_id"]: case for case in gold["cases"]}
    measured = [{case["case_id"]: case for case in report["cases"]} for report in (start, end)]
    record_maps = [
        tuple({row[key]: row for row in rows(ROOT / stage["release"], group)}
              for group, key in (("tables", "table_id"), ("forms", "form_id")))
        for stage in endpoints
    ]
    files = {item["sha256"]: item["original_name"] for item in rows(ROOT / endpoints[-1]["release"], "files")}
    sections = []
    verified = set()
    for title, ids in (("Measured improvements", wins), ("Remaining C4 failures", failures)):
        sections.append(f"<h2>{title}</h2>")
        for ident in ids:
            case = annotations[ident]
            source = gold["sources"][case["source_key"]]
            pdf = ROOT / spec["raw"] / files[source["sha256"]]
            if pdf not in verified:
                if file_sha256(pdf) != source["sha256"]:
                    raise ValueError(f"spot-check PDF hash mismatch: {pdf.name}")
                verified.add(pdf)
            a, b = [stage[ident] for stage in measured]
            left, right = [matched_records(case_result, *maps) for case_result, maps in zip((a, b), record_maps)]
            parts = annotated_parts(case)
            recovered = []
            if case["kind"] == "page_phrases":
                recovered = [item for item in a["metrics"]["missing"] if item not in b["metrics"]["missing"]]
            note = ""
            if recovered:
                note = "<p>Recovered phrase: " + escape(", ".join(item["phrase"] for item in recovered)) + "</p>"
            pictures = []
            for page in case["page_numbers"]:
                phrases = [item["phrase"] for item in recovered if item["page"] == page]
                region = (parts.get(page) or (phrase_box(pdf, page, phrases) if phrases else None)
                          or evidence_box(case, page, left[0] + right[0], left[1] + right[1]))
                url = crop_pdf(pdf, page, region)
                pictures.append(f'<figure><img loading="lazy" alt="Upright PDF evidence, page {page}" src="{url}">'
                                f"<figcaption>Page {page}</figcaption></figure>")
            sections.append(f"<article><h3>{escape(ident)}</h3><p>{escape(pdf.name)}</p>{note}"
                            f'<div class="predictions"><section><h4>C0</h4><pre>{prediction(a, *left)}</pre></section>'
                            f'<section><h4>C4</h4><pre>{prediction(b, *right)}</pre></section></div>'
                            f'<div class="crops">{"".join(pictures)}</div></article>')
    output.write_text("""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Track A ablation spot-check</title>
<style>
:root{font:16px/1.5 system-ui;color:#172d32;background:#edf2f1}
body{max-width:76rem;margin:0 auto;padding:2rem}
article{background:white;border:1px solid #ccd8d4;border-radius:10px;padding:1rem 1.25rem;margin:1rem 0 2rem}
h3,h4,p,figure{margin:.3rem 0} h3{overflow-wrap:anywhere}
.predictions,.crops{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,24rem),1fr));gap:1rem;margin-top:1rem}
pre{background:#f1f5f4;padding:.8rem;white-space:pre-wrap;overflow-wrap:anywhere;max-height:16rem;overflow:auto}
img{display:block;max-width:100%;height:auto;border:1px solid #ccd8d4} figcaption{color:#496264}
</style>
<h1>Track A ablation spot-check</h1>
<p>Compare the two extraction excerpts with the upright source crops. Printed page numbers can differ from PDF page indices.</p>
""" + "\n".join(sections) + "\n</html>\n", encoding="utf-8", newline="\n")
