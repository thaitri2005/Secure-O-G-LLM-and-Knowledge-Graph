"""Apply exported Human Gold Workbench decisions back to source files and rebuild track_a_gold_v1.json.

    python scripts/apply_human_gold_review.py --decisions path/to/human_gold_decisions.json [--raw data/raw]

For every case marked ``status == "approved"`` in the exported JSON:
1. If ``edited`` is true (or ground truth differs from the current manifest), writes the reviewer's corrected ground
   truth back to its authoritative source file (CSV, page JSON, or ``track_a_gold_v1.spec.json``).
2. Writes/updates the tracked verification record ``docs/tracks/A-ingestion/HUMAN_GOLD_REVIEW.md`` naming the human
   reviewer and listing every approved case (date, status, whether corrected, reviewer note).
3. Updates ``case_verification_overrides`` in ``configs/benchmarks/track_a_gold_v1.spec.json``.
4. Rebuilds ``configs/benchmarks/track_a_gold_v1.json`` via ``scripts/build_track_a_gold.py`` so approved cases flip to
   ``verification_status: "human_verified"`` and pass schema + contract validation.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

REPO = Path(__file__).resolve().parents[1]
DEFAULT_DOC = "docs/tracks/A-ingestion/HUMAN_GOLD_REVIEW.md"


def _write_csv(path: Path, rows: list[list[str]]) -> None:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for row in rows:
        writer.writerow(["" if cell is None else str(cell) for cell in row])
    path.write_text(buf.getvalue(), encoding="utf-8", newline="\n")


def _write_json(path: Path, data: Any, indent: int = 2) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=indent) + "\n", encoding="utf-8", newline="\n")


def apply_ground_truth_edit(case: dict, new_truth: dict, spec: dict, eval_cfg: dict, root: Path = REPO) -> str:
    """Write ``new_truth`` back to the authoritative source of ``case``; returns relative path modified."""
    src = case["source"]
    kind = case["kind"]

    # 1. CSV-backed table_grid or form_kv
    if src.get("csv"):
        csv_path = root / src["csv"]
        if kind == "table_grid":
            _write_csv(csv_path, new_truth["grid"])
            return src["csv"]
        if kind == "form_kv":
            pairs = new_truth["pairs"]
            if src["file"].startswith("data/gold/"):
                rows = [["block", "field", "value"]] + [[p.get("block", ""), p["key"], p["value"]] for p in pairs]
                _write_csv(csv_path, rows)
                return src["csv"]
            rows = [["block", "key", "value"]] + [[p.get("block", ""), p["key"], p["value"]] for p in pairs]
            _write_csv(csv_path, rows)
            manifest_path = root / src["file"]
            records = json.loads(manifest_path.read_text(encoding="utf-8"))
            for rec in records:
                if rec.get("id") == src.get("entry"):
                    rec["pairs"] = [{"block": p.get("block", ""), "key": p["key"], "value": p["value"]} for p in pairs]
            _write_json(manifest_path, records, indent=2)
            return f"{src['csv']}, {src['file']}"

    # 2. Page phrases in data/gold/ingestion/pages/*.json
    if kind == "page_phrases" and src["file"].startswith("data/gold/"):
        page_path = root / src["file"]
        record = json.loads(page_path.read_text(encoding="utf-8"))
        allowed = set(eval_cfg["phrase_item_types"])
        by_id = {item["id"]: item for item in record["items"]}
        scored_ids = [iid for iid in record["reading_order"] if by_id[iid]["type"] in allowed]
        new_phrases = list(new_truth["phrases"][0]["phrases"])
        # Update existing scored items in order, removing trailing ones or adding new text items if count changed
        keep_order = []
        phrase_idx = 0
        for iid in record["reading_order"]:
            item = by_id[iid]
            if item["type"] in allowed:
                if phrase_idx < len(new_phrases):
                    item["text"] = new_phrases[phrase_idx]
                    phrase_idx += 1
                    keep_order.append(iid)
                else:
                    record["items"] = [it for it in record["items"] if it["id"] != iid]
            else:
                keep_order.append(iid)
        while phrase_idx < len(new_phrases):
            new_id = f"#/texts/human_{phrase_idx + 1}"
            record["items"].append({"id": new_id, "type": "text", "text": new_phrases[phrase_idx], "section": None,
                                    "bbox": [0.0, 0.0, 1.0, 1.0]})
            keep_order.append(new_id)
            phrase_idx += 1
        record["reading_order"] = keep_order
        _write_json(page_path, record, indent=2)
        return src["file"]

    # 3. Curated text-layer cases in track_a_gold_v1.spec.json
    if src["file"].endswith("track_a_gold_v1.spec.json"):
        entry = next((e for e in spec["text_layer_cases"] if e["case_id"] == case["case_id"]), None)
        if entry is None:
            raise ValueError(f"{case['case_id']}: not found in spec text_layer_cases")
        if kind == "table_grid":
            entry["grid"] = new_truth["grid"]
            entry["header_rows"] = int(new_truth["header_rows"])
        elif kind == "keyed_cells":
            entry["cells"] = new_truth["cells"]
        elif kind == "form_kv":
            old_pairs = entry["pairs"]
            updated_pairs = []
            for idx, p in enumerate(new_truth["pairs"]):
                base = dict(old_pairs[idx]) if idx < len(old_pairs) else {"verify": {"direction": "right"}}
                base["block"] = p.get("block", "")
                base["key"] = p["key"]
                base["value"] = p["value"]
                if p.get("masked"):
                    base["masked"] = True
                else:
                    base.pop("masked", None)
                how = base.get("verify") or {}
                if "grid" in how and how["grid"] in entry.get("verify_grids", {}):
                    g = entry["verify_grids"][how["grid"]]["grid"]
                    r, c = how["row"], how["col"]
                    if r < len(g) and c < len(g[r]):
                        g[r][c] = p["value"]
                updated_pairs.append(base)
            entry["pairs"] = updated_pairs
        return src["file"]

    # 4. Log join pairs in track_a_gold_v1.spec.json
    if kind == "table_join":
        pages = list(new_truth["pages"])
        for block in spec["log_joins"]:
            for pair in block["pairs"]:
                sk = pair.get("source_key", block["source_key"])
                if sk == case["source_key"] and list(pair["pages"]) == pages:
                    pair["expected"] = new_truth["expected"]
                    return "configs/benchmarks/track_a_gold_v1.spec.json"

    raise ValueError(f"{case['case_id']}: unsupported editable source for kind {kind!r}")


def write_review_markdown(doc_path: Path, reviewer: str, exported_at: str, rows: list[dict]) -> None:
    lines = [
        "# Track A Human-Verified Gold Review Record",
        "",
        f"- **Verified by:** {reviewer}",
        f"- **Review exported at:** `{exported_at}`",
        f"- **Approved human-verified cases:** `{len(rows)}` "
        f"(`{sum(1 for r in rows if r['edited'])}` corrected during review, "
        f"`{sum(1 for r in rows if not r['edited'])}` confirmed verbatim against source PDF render)",
        "- **Protocol:** Blind side-by-side inspection against upright original PDF renders (`pypdfium2`) in the "
        "offline Human Gold Workbench (`scripts/build_human_gold_workbench.py`), without displaying K1 pipeline output.",
        "",
        "| # | Case ID | Stratum | Kind | Pages | Action | Reviewer Note |",
        "|---:|---|---|---|---|---|---|",
    ]
    for idx, row in enumerate(rows, 1):
        action = "Corrected & Approved" if row["edited"] else "Approved verbatim"
        note = (row.get("note") or "—").replace("|", "\\|")
        pages = ",".join(map(str, row["pages"]))
        lines.append(f"| {idx} | `{row['case_id']}` | `{row['stratum']}` | `{row['kind']}` | p.{pages} | {action} | {note} |")
    doc_path.parent.mkdir(parents=True, exist_ok=True)
    doc_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def apply_review(decisions_path: Path, *, spec_path: Path, gold_path: Path, raw_dir: Path | None,
                 doc_rel: str = DEFAULT_DOC, root: Path = REPO) -> dict[str, Any]:
    payload = json.loads(decisions_path.read_text(encoding="utf-8"))
    reviewer = (payload.get("reviewer") or "").strip()
    if not reviewer:
        raise ValueError("decisions JSON must contain a non-empty 'reviewer' name")
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    by_id = {c["case_id"]: c for c in gold["cases"]}
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    eval_cfg = json.loads((root / spec["eval_config"]).read_text(encoding="utf-8"))

    modified_files: set[str] = set()
    existing_overrides = {o["case_id"]: dict(o) for o in spec.get("case_verification_overrides", [])}
    review_rows: list[dict] = []

    for case_id, rec in sorted((payload.get("cases") or {}).items()):
        if case_id not in by_id:
            raise ValueError(f"unknown case_id in decisions: {case_id!r}")
        if rec.get("status") != "approved":
            continue
        case = by_id[case_id]
        new_truth = rec["ground_truth"]
        changed = new_truth != case.get("ground_truth")
        if changed:
            touched = apply_ground_truth_edit(case, new_truth, spec, eval_cfg, root=root)
            modified_files.update(s.strip() for s in touched.split(","))
        note = (rec.get("note") or "").strip()
        override: dict[str, Any] = {
            "case_id": case_id,
            "verified_by": reviewer,
            "documented_in": doc_rel,
            "verified_at": rec.get("reviewed_at") or payload.get("exported_at", ""),
        }
        if note:
            override["note"] = note
        elif changed:
            override["note"] = "corrected against source PDF render"
        existing_overrides[case_id] = override
        review_rows.append({
            "case_id": case_id,
            "stratum": case["stratum"],
            "kind": case["kind"],
            "pages": case["page_numbers"],
            "edited": bool(changed or rec.get("edited")),
            "note": override.get("note", ""),
        })

    if not review_rows:
        raise ValueError("no approved cases found in decisions JSON (click 'Approve' on reviewed cases before exporting)")

    doc_path = root / doc_rel
    write_review_markdown(doc_path, reviewer, payload.get("exported_at", ""), review_rows)
    modified_files.add(doc_rel)

    spec["case_verification_overrides"] = [existing_overrides[k] for k in sorted(existing_overrides)]
    spec_text = json.dumps(spec, ensure_ascii=False, indent=1) + "\n"
    spec_path.write_text(spec_text, encoding="utf-8", newline="\n")
    modified_files.add(spec_path.resolve().relative_to(root.resolve()).as_posix())

    cmd = [sys.executable, str(root / "scripts/build_track_a_gold.py"), "build",
           "--spec", str(spec_path), "--out", str(gold_path)]
    if raw_dir is not None and raw_dir.is_dir():
        cmd += ["--raw", str(raw_dir)]
    env = dict(__import__("os").environ, PYTHONPATH=str(root / "src"), PYTHONDONTWRITEBYTECODE="1")
    run = subprocess.run(cmd, cwd=root, env=env, capture_output=True, text=True, timeout=600)
    if run.returncode != 0:
        raise RuntimeError(f"build_track_a_gold.py failed:\n{run.stderr}\n{run.stdout}")
    modified_files.add(gold_path.resolve().relative_to(root.resolve()).as_posix())

    return {
        "reviewer": reviewer,
        "approved_cases": len(review_rows),
        "edited_cases": sum(1 for r in review_rows if r["edited"]),
        "total_human_verified_in_spec": len(spec["case_verification_overrides"]),
        "modified_files": sorted(modified_files),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--decisions", type=Path, required=True, help="Exported human_gold_decisions.json")
    parser.add_argument("--spec", type=Path, default=REPO / "configs/benchmarks/track_a_gold_v1.spec.json")
    parser.add_argument("--gold", type=Path, default=REPO / "configs/benchmarks/track_a_gold_v1.json")
    parser.add_argument("--raw", type=Path, default=REPO / "data/raw")
    parser.add_argument("--doc", type=str, default=DEFAULT_DOC)
    args = parser.parse_args(argv)
    try:
        result = apply_review(args.decisions, spec_path=args.spec, gold_path=args.gold, raw_dir=args.raw,
                              doc_rel=args.doc, root=REPO)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except Exception as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
