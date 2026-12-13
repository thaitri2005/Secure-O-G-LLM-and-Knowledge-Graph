"""Load and check Track A gold, resolve cases against K1 releases, score them and assemble the report (WS1, design 2).

Inputs are read-only: the gold manifest (and git-ignored overlays), one or more K1 releases, optionally a QA ledger,
verified sidecars, offline judge files and the raw PDFs (only to explain empty pages). Nothing here writes into a
release. Invalid input raises ``InputError`` (the CLI exits 2 and writes nothing).

Allowed imports (design addendum B-7): ``eval_metrics``, ``k1_validate`` and, lazily, ``text_layer`` and
``sidecars.load_verified_sidecars``. No K1 build/export or extraction module is imported.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import re
import subprocess
from typing import Any

from . import eval_metrics as em

REPO = Path(__file__).resolve().parents[3]
SCHEMA_GOLD = REPO / "configs/benchmarks/track_a_gold.schema.json"
SCHEMA_JUDGE = REPO / "configs/benchmarks/track_a_judge.schema.json"
SCHEMA_GATES = REPO / "configs/benchmarks/track_a_gates.schema.json"
DEFAULT_CONFIG = REPO / "configs/benchmarks/track_a_eval_v1.json"
VISUAL_READERS = ("human_render", "render_transcription", "render_inspection")
STRATA = ("native_table", "multipage_table", "rotated_table", "rimbase_form", "ocr_scan", "cost_sensitive", "page_text")
GROUPS = ("demo_release", "local_not_in_demo", "preserved_holdout", "overlay")
LIMITATION = ("independent_text_layer means different software read the same embedded text; it can catch reader, "
              "pairing and structure errors, not errors in the PDF's own text layer.")
NO_HUMAN = "NOT EVALUATED (no human_verified cases; owner decision R3-6)"


class InputError(Exception):
    """Invalid input: the evaluator exits 2 and writes nothing. The message names the file and the JSON path."""


# --------------------------------------------------------------------------------------------------- basic loading
def derive_reference_source(reference_reader: str, k1_reader: str) -> str:
    """Reader rule of design 2.2 with addendum R3-11; ``mixed`` against a pdfium reference counts as same reader."""
    if reference_reader in VISUAL_READERS:
        return reference_reader
    if reference_reader == "undocumented":
        return "undocumented"
    if reference_reader == "ocr" or k1_reader == "ocr":
        return "independent_reader"
    if reference_reader == "pdfium" and k1_reader in ("pdfium_text_layer", "mixed"):
        return "same_text_layer"
    return "independent_text_layer"


def basis_label(verification_status: str, reference_source: str) -> str:
    """Markdown wording rule (addendum R3-6 point 7): plain "accuracy" only for human_verified + human_render."""
    if verification_status == "human_verified":
        if reference_source == "human_render":
            return "accuracy"
        return f"agreement vs human-verified reference ({reference_source})"
    if reference_source == "same_text_layer":
        return "consistency (same reader) vs silver reference"
    if reference_source == "undocumented":
        return "agreement vs silver reference (method undocumented)"
    return f"accuracy vs silver reference ({reference_source})"


def sha256_lf(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def load_json(path: Path, what: str) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise InputError(f"{what} {path}: file not found") from error
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InputError(f"{what} {path}: cannot read JSON: {error}") from error


def validate_schema(document: Any, schema_path: Path, label: str) -> None:
    import jsonschema

    schema = load_json(schema_path, "schema")
    errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(document), key=lambda e: list(e.absolute_path))
    if errors:
        first = errors[0]
        raise InputError(f"{label}: schema error at /{'/'.join(map(str, first.absolute_path))}: {first.message[:300]}")


def load_config(path: Path | None) -> dict:
    cfg = dict(em.DEFAULT_CONFIG)
    cfg.update(load_json(path or DEFAULT_CONFIG, "eval config"))
    for key in ("number_locale", "unit_aliases", "currency_symbols", "mask_values", "flag_severities",
                "min_page_words", "match_min_overlap"):
        if key not in cfg:
            raise InputError(f"eval config {path}: missing key {key}")
    return cfg


def verifier_documented(documented_in: str, verified_by: str, repo: Path = REPO) -> bool:
    """Addendum R3-6 point 3: ``documented_in`` is a file inside the repository whose text contains the verifier name
    as a distinct word-bounded string."""
    path = (repo / documented_in).resolve()
    try:
        path.relative_to(repo.resolve())
        clean = verified_by.strip()
        text = path.read_text(encoding="utf-8", errors="replace")
        return bool(clean) and re.search(rf"(?<!\w){re.escape(clean)}(?!\w)", text) is not None
    except (ValueError, OSError):
        return False


def check_case_rules(cases: list[dict], sources: dict, label: str, known_ids: set[str] | None = None) -> None:
    seen = set(known_ids or ())
    for index, case in enumerate(cases):
        where = f"{label}: /cases/{index} ({case.get('case_id')})"
        if case["case_id"] in seen:
            raise InputError(f"{where}: duplicate case_id")
        seen.add(case["case_id"])
        pages = case["page_numbers"]
        if any(b <= a for a, b in zip(pages, pages[1:])):
            raise InputError(f"{where}: page_numbers must be strictly increasing")
        if case["source_key"] not in sources:
            raise InputError(f"{where}: source_key {case['source_key']!r} not in sources")
        expected = derive_reference_source(case["reference_reader"], case["k1_reader_expected"])
        if case["reference_source"] != expected:
            raise InputError(f"{where}: reference_source {case['reference_source']!r} differs from the reader rule "
                             f"({expected!r})")
        if case["verification_status"] == "human_verified":
            src = case["source"]
            if (case["reference_source"] != "human_render" or not case.get("verification_caveat")
                    or not src.get("documented_in") or not src.get("verified_by")
                    or case["annotation_basis"] != "named_human_verification"):
                raise InputError(f"{where}: human_verified needs human_render, a caveat, annotation_basis "
                                 f"named_human_verification, source.verified_by and source.documented_in")
            if not verifier_documented(src["documented_in"], src["verified_by"]):
                raise InputError(f"{where}: source.documented_in {src['documented_in']!r} must be a repository file "
                                 f"that names source.verified_by {src['verified_by']!r} (addendum R3-6 point 3)")
        elif case["annotation_basis"] == "named_human_verification":
            raise InputError(f"{where}: named_human_verification must be human_verified")


def load_gold(path: Path) -> dict:
    """Schema plus field rules of design 2.2 / addendum R3-6; any violation raises ``InputError``."""
    gold = load_json(path, "gold")
    validate_schema(gold, SCHEMA_GOLD, f"gold {path}")
    check_case_rules(gold["cases"], gold["sources"], f"gold {path}")
    cited = {c["source_key"] for c in gold["cases"]}
    for key, src in gold["sources"].items():
        if "gold" in src["purposes"] and key not in cited:
            raise InputError(f"gold {path}: /sources/{key}: purpose gold but cited by no case")
        if src["purposes"] == ["rbac_holdout"] and key in cited:
            raise InputError(f"gold {path}: /sources/{key}: rbac_holdout source cited by a case")
    counts: Counter = Counter()
    for case in gold["cases"]:
        for ref in {case["source"].get("file"), case["source"].get("csv"),
                    (case.get("ground_truth_ref") or {}).get("file")} - {None}:
            counts[ref] += 1
    for index, row in enumerate(gold.get("source_registry", [])):
        if row["case_count"] != counts.get(row["file"], 0):
            raise InputError(f"gold {path}: /source_registry/{index} ({row['file']}): case_count {row['case_count']} "
                             f"!= {counts.get(row['file'], 0)} citing cases")
    gold["_sha256"] = sha256_lf(Path(path))
    gold["_path"] = str(path)
    return gold


def overlay_ignored(path: Path, repo: Path = REPO) -> str:
    """Accept an overlay only when it cannot be committed by accident (design 2.2, R2-17)."""
    resolved = Path(path).resolve()
    try:
        resolved.relative_to(repo.resolve())
    except ValueError:
        return "outside_repository"
    try:
        run = subprocess.run(["git", "check-ignore", "-q", "--", str(resolved)], cwd=repo, capture_output=True,
                             timeout=10)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise InputError(f"overlay {path}: cannot confirm the overlay is git-ignored ({type(error).__name__})") from error
    if run.returncode == 0:
        return "git_ignored"
    if run.returncode == 1:
        raise InputError(f"overlay {path}: overlay must be git-ignored")
    raise InputError(f"overlay {path}: cannot confirm the overlay is git-ignored (git exit {run.returncode})")


def load_overlay(path: Path, gold: dict) -> list[dict]:
    status = overlay_ignored(path)
    overlay = load_json(path, "overlay")
    validate_schema(overlay, SCHEMA_GOLD, f"overlay {path}")
    for key, src in overlay["sources"].items():
        if key in gold["sources"] and gold["sources"][key]["sha256"] != src["sha256"]:
            raise InputError(f"overlay {path}: /sources/{key} conflicts with the gold source of the same key")
    gold["sources"].update({k: v for k, v in overlay["sources"].items() if k not in gold["sources"]})
    check_case_rules(overlay["cases"], gold["sources"], f"overlay {path}", {c["case_id"] for c in gold["cases"]})
    for case in overlay["cases"]:
        case["_overlay"] = {"file": str(path), "check": status}
    return overlay["cases"]


# ---------------------------------------------------------------------------------------------------- releases
def read_jsonl(path: Path) -> list[dict]:
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except FileNotFoundError:
        return []
    except (OSError, json.JSONDecodeError) as error:
        raise InputError(f"release file {path}: cannot read JSONL: {error}") from error


def table_number(table_id: str) -> int:
    match = re.search(r":t(\d+)$", table_id or "")
    return int(match.group(1)) if match else 1 << 30


class Release:
    def __init__(self, path: Path, given: str):
        self.path, self.given = Path(path), given
        if not (self.path / "manifest.json").is_file():
            raise InputError(f"release {given}: manifest.json not found")
        self.manifest = load_json(self.path / "manifest.json", "release manifest")
        sums = self.path / "SHA256SUMS"
        self.sha256sums_sha256 = sha256_file(sums) if sums.is_file() else None
        self.identity = self.manifest.get("identity") or self.sha256sums_sha256 or "unknown"
        self.report_key = self.identity[:12]
        self.files = read_jsonl(self.path / "files.jsonl")
        self.pages = read_jsonl(self.path / "pages.jsonl")
        self.chunks = read_jsonl(self.path / "chunks.jsonl")
        self.tables = read_jsonl(self.path / "tables.jsonl")
        self.forms = read_jsonl(self.path / "forms.jsonl")
        self.by_sha = {row["sha256"]: row for row in self.files if row.get("sha256")}
        self.page_row = {(p["file_id"], p["page"]): p for p in self.pages}
        self.tables_on = defaultdict(list)
        for table in self.tables:
            for page in table.get("pages") or []:
                self.tables_on[(table["file_id"], page)].append(table)
        for key in self.tables_on:
            self.tables_on[key].sort(key=lambda t: table_number(t["table_id"]))
        self.chunks_of_table, self.chunks_of_form, self.chunks_on = defaultdict(list), defaultdict(list), defaultdict(list)
        for chunk in self.chunks:
            if chunk.get("table_id"):
                self.chunks_of_table[chunk["table_id"]].append(chunk)
            if chunk.get("form_id"):
                self.chunks_of_form[chunk["form_id"]].append(chunk)
            for page in chunk.get("pages") or [chunk.get("page")]:
                self.chunks_on[(chunk["file_id"], page)].append(chunk)
        self.forms_on = defaultdict(list)
        for form in self.forms:
            self.forms_on[(form["file_id"], form["page"])].append(form)
        self._validator = None

    def validator(self) -> dict:
        if self._validator is None:
            from . import k1_validate

            try:
                result = k1_validate.summary(self.path)
                self._validator = {"status": result["status"], "error_count": len(result["errors"]),
                                   "errors": result["errors"][:20], "counts": result["counts"]}
            except Exception as error:  # noqa: BLE001 - an unreadable package is reported, never fatal here
                self._validator = {"status": "fail", "error_count": 1,
                                   "errors": [f"package could not be read: {type(error).__name__}: {error}"],
                                   "counts": {}}
        return self._validator

    def page_mode(self, file_id: str, page: int) -> str | None:
        row = self.page_row.get((file_id, page)) or {}
        return row.get("mode") or row.get("conversion_mode")


# -------------------------------------------------------------------------------------------- external references
def resolve_pointer(document: Any, pointer: str) -> Any:
    value = document
    for part in pointer.split("/")[1:]:
        part = part.replace("~1", "/").replace("~0", "~")
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def apply_filter(items: Any, filter_: dict | None) -> Any:
    if not filter_ or not isinstance(items, list):
        return items
    return [item for item in items if all(item.get(k) == v for k, v in filter_.items())]


def adapt(adapter: str, items: Any, case: dict) -> dict:
    """Turn the selected reference items into ground truth of the case's kind (no values are stored in the manifest)."""
    page = case["page_numbers"][0]
    if adapter == "preserved_table_cells/1":
        return {"cells": [{"row_key": c["row"], "column": c["column"], "value": c["value"]} for c in items]}
    if adapter == "preserved_phrases/1":
        return {"phrases": [{"page": page, "phrases": list(items)}]}
    if adapter == "validation_reference/1":
        if isinstance(items, list):  # probes of one (document, page)
            phrases = []
            for probe in items:
                if probe.get("value") in (None, ""):
                    continue
                label = em.norm_text(probe.get("label"))
                phrases.append(f"{label} {probe['value']}" if probe["kind"] == "field" and label else probe["value"])
            return {"phrases": [{"page": page, "phrases": phrases}]}
        key_col = items["key_col"]
        key_index = items["positions"][key_col][0]
        cells = []
        for row in items["rows"]:
            for j, (position, label) in enumerate(items["positions"]):
                if j == key_col or row[j] is None:
                    continue
                cells.append({"row_key": row[key_col], "column": label, "column_index": position, "value": row[j]})
        return {"cells": cells, "key_column_index": key_index, "_bbox": items.get("bbox")}
    raise InputError(f"case {case['case_id']}: unknown adapter {adapter}")


class References:
    def __init__(self, cases: dict[str, dict]):
        self.cases, self.files, self.truths = cases, {}, {}

    def truth(self, case: dict) -> tuple[dict | None, str | None]:
        if "ground_truth" in case:
            return case["ground_truth"], None
        if case["case_id"] in self.truths:
            return self.truths[case["case_id"]]
        ref = case["ground_truth_ref"]
        path = REPO / ref["file"]
        if ref["file"] not in self.files:
            self.files[ref["file"]] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
        document = self.files[ref["file"]]
        if document is None:
            result = (None, "reference_file_absent")
        else:
            try:
                items = apply_filter(resolve_pointer(document, ref["pointer"]), ref.get("filter"))
            except (KeyError, IndexError, ValueError, TypeError):
                items = None
            if items is None:
                result = (None, "reference_pointer_invalid")
            elif canonical_sha256(items) != ref["sha256"]:
                result = (None, "reference_digest_mismatch")
            else:
                truth = adapt(ref["adapter"], items, case)
                for other in ref.get("dedupe_against", []):
                    prior, _ = self.truth(self.cases[other])
                    if prior and "cells" in truth:
                        seen = {(c["row_key"], c["column"]) for c in prior.get("cells", [])}
                        truth["cells"] = [c for c in truth["cells"] if (c["row_key"], c["column"]) not in seen]
                result = (truth, None)
        self.truths[case["case_id"]] = result
        return result


# --------------------------------------------------------------------------------------------------- resolution
def overlap_over_smaller(a: list[float], b: list[float]) -> float:
    width = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return width * height / smaller if smaller > 0 else 0.0


def table_box(table: dict, page: int) -> list[float] | None:
    boxes = [p["bbox"] for p in table.get("parts") or [] if p.get("page") == page and p.get("bbox")]
    boxes += [r["bbox"] for r in table.get("regions") or [] if r.get("page") == page and r.get("bbox")]
    if not boxes:
        return None
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def iou(a: list[float], b: list[float]) -> float:
    width = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - width * height
    return width * height / union if union > 0 else 0.0


def match_table(release: Release, file_id: str, pages: list[int], bbox: list[float] | None,
                threshold: float, candidates_out: list | None = None) -> tuple[dict | None, float | None]:
    """Gate: overlap-over-smaller-box >= ``threshold`` on the first gold page (design 2.5 step 2). Rank among the
    tables that pass the gate: highest IoU, then lower table number. The IoU rank keeps a page-wide table that merely
    contains the gold box from winning over the table that is the gold region (WS1 deviation, recorded)."""
    candidates = [t for t in release.tables_on.get((file_id, pages[0]), []) if set(pages) <= set(t.get("pages") or [])]
    if bbox is None:
        return (candidates[0], None) if candidates else (None, None)
    scored = []
    for table in candidates:
        box = table_box(table, pages[0])
        scored.append((table, overlap_over_smaller(box, bbox) if box else 0.0, iou(box, bbox) if box else 0.0))
    if candidates_out is not None:
        candidates_out.extend({"table_id": t["table_id"], "overlap": round(o, 4), "iou": round(i, 4)}
                              for t, o, i in scored)
    passing = [s for s in scored if s[1] >= threshold]
    if not passing:
        return None, (max(s[1] for s in scored) if scored else None)
    best = max(passing, key=lambda s: (s[2], -table_number(s[0]["table_id"])))
    return best[0], best[1]


def pred_table(table: dict, pages: list[int]) -> tuple[dict, list[int] | None]:
    """The matched table restricted to the gold pages when it spans more pages (design 2.5 step 2)."""
    if set(table.get("pages") or []) <= set(pages):
        return {"grid": table.get("grid") or [], "header_rows": table.get("header_rows") or 0}, None
    rows, used = em.restrict_rows(table, pages)
    return {"grid": rows, "header_rows": table.get("header_rows") or 0}, used


def table_reader(tables: list[dict], pages: list[int], release: Release) -> str | None:
    kinds = set()
    for table in tables:
        for part in table.get("parts") or []:
            if part.get("page") not in pages:
                continue
            ref = str(part.get("source_ref") or "")
            kinds.add("pdfium_text_layer" if ref.startswith("textlayer:") else "docling")
    if not kinds:
        return None
    if tables and all(release.page_mode(tables[0]["file_id"], p) == "ocr" for p in pages):
        return "ocr"
    return kinds.pop() if len(kinds) == 1 else "mixed"


def any_review(chunks: list[dict]) -> bool:
    return any(c.get("quality") == "review" for c in chunks)


class Context:
    def __init__(self, gold: dict, releases: list[Release], cfg: dict, references: References,
                 ledger: dict | None):
        self.gold, self.releases, self.cfg, self.refs, self.ledger = gold, releases, cfg, references, ledger


def evaluate_case(case: dict, ctx: Context) -> dict:
    source = ctx.gold["sources"][case["source_key"]]
    result: dict[str, Any] = {
        "case_id": case["case_id"], "kind": case["kind"], "stratum": case["stratum"],
        "verification_status": case["verification_status"], "reference_source_manifest": case["reference_source"],
        "reference_source": case["reference_source"], "tags": case["tags"],
        "counted": not any(t.startswith("duplicate_page_of:") for t in case["tags"]),
        "cohort": next((t.split(":", 1)[1] for t in case["tags"] if t.startswith("cohort:")), "-"),
        "status": "EVALUATED", "reason": None, "release": None, "matched": {}, "metrics": {},
        "defective": None, "flagged_review": None, "actual_reader": None, "k1_reader_changed": False}
    if "synthetic_source" in case["tags"]:
        result["cohort"] = "synthetic_source"
    if case.get("_overlay"):
        result["group"] = "overlay"
    elif "ground_truth_ref" in case:
        result["group"] = "preserved_holdout"
    else:
        result["group"] = "demo_release" if source.get("in_demo_release") else "local_not_in_demo"
    release_index = next((i for i, r in enumerate(ctx.releases) if source["sha256"] in r.by_sha), None)
    if release_index is None:
        result.update(status="NOT_IN_RELEASE", reason="NOT_IN_RELEASE")
        return result
    truth, reason = ctx.refs.truth(case)
    if truth is None:
        result.update(status="NOT_EVALUATED", reason=f"NOT_EVALUATED: {reason}")
        return result
    release = ctx.releases[release_index]
    if result["group"] in ("demo_release", "local_not_in_demo"):
        result["group"] = "demo_release" if release_index == 0 else "local_not_in_demo"
    result["release"] = release.report_key
    file_id = release.by_sha[source["sha256"]]["file_id"]
    pages = case["page_numbers"]
    scorer = {"table_grid": score_table_grid, "table_join": score_join, "form_kv": score_form,
              "keyed_cells": score_keyed, "page_phrases": score_phrases}[case["kind"]]
    scorer(case, truth, release, file_id, pages, ctx, result)
    actual = result["actual_reader"]
    if actual and actual != case["k1_reader_expected"]:
        result["k1_reader_changed"] = True
        result["reference_source"] = derive_reference_source(case["reference_reader"], actual)
    return result


def score_table_grid(case, truth, release, file_id, pages, ctx, result):
    candidates: list = []
    table, score = match_table(release, file_id, pages, case.get("bbox"), ctx.cfg["match_min_overlap"], candidates)
    result["matched"] = {"table_id": table["table_id"] if table else None,
                         "overlap": None if score is None else round(score, 4), "candidates": candidates}
    if table is None:
        result["reason"] = "TABLE_NOT_FOUND"
        result["metrics"] = em.table_scores(truth, None, ctx.cfg)
        result["defective"], result["flagged_review"] = True, False
        return
    pred, used = pred_table(table, pages)
    if used is not None:
        result["matched"]["restricted_to_parts"] = used
    metrics = em.table_scores(truth, pred, ctx.cfg)
    result["metrics"] = metrics
    header = metrics["header_alignment"]["value"]
    result["defective"] = (not metrics["dimension"]["exact"] or (header is not None and header < 1)
                           or bool(metrics["numeric"]["non_exact"]) or metrics["record_drop"]["numerator"] > 0)
    chunks = [c for c in release.chunks_of_table.get(table["table_id"], [])
              if set(c.get("pages") or [c.get("page")]) & set(pages)]
    result["matched"]["chunk_ids"] = sorted(c["chunk_id"] for c in chunks)
    result["flagged_review"] = any_review(chunks)
    result["actual_reader"] = table_reader([table], pages, release)


def score_join(case, truth, release, file_id, pages, ctx, result):
    on_pages = {t["table_id"]: t for p in pages for t in release.tables_on.get((file_id, p), [])}
    joined = [t for t in on_pages.values() if (t.get("join") or {}).get("status") == "joined"
              and set(pages) <= set(t.get("pages") or [])]
    predicted = "joined" if joined else "separate"
    uncertain = sorted(t["table_id"] for t in on_pages.values() if (t.get("join") or {}).get("status") == "uncertain")
    result["matched"] = {"table_ids": sorted(on_pages), "joined_table": joined[0]["table_id"] if joined else None,
                         "uncertain": uncertain}
    result["metrics"] = {"expected": truth["expected"], "predicted": predicted,
                         "correct": predicted == truth["expected"]}
    result["defective"] = predicted != truth["expected"]
    chunks = [c for t in on_pages.values() for c in release.chunks_of_table.get(t["table_id"], [])]
    result["flagged_review"] = any_review(chunks)
    result["actual_reader"] = table_reader(list(on_pages.values()), pages, release)
    if not on_pages:
        result["reason"] = "TABLE_NOT_FOUND"


def score_form(case, truth, release, file_id, pages, ctx, result):
    forms = sorted((f for p in pages for f in release.forms_on.get((file_id, p), [])),
                   key=lambda f: table_number(f["form_id"].replace(":f", ":t")))
    fields = [{"key": field.get("key"), "value": field.get("value")} for f in forms for field in f.get("fields") or []]
    metrics = em.kv_scores(truth["pairs"], fields, truth["complete"], ctx.cfg)
    result["metrics"] = metrics
    result["matched"] = {"form_ids": [f["form_id"] for f in forms]}
    if not forms:
        result["reason"] = "FORM_NOT_FOUND"
    recall = metrics["exact"]["recall"]["value"]
    result["defective"] = not forms or recall is None or recall < 1 or metrics["blank_filled"] > 0
    chunks = [c for f in forms for c in release.chunks_of_form.get(f["form_id"], [])]
    result["flagged_review"] = any_review(chunks)
    if forms:
        result["actual_reader"] = ("pdfium_text_layer" if all(f.get("text_layer_only") for f in forms) else "docling")


def score_keyed(case, truth, release, file_id, pages, ctx, result):
    bbox = case.get("bbox") or truth.get("_bbox")
    if bbox is not None:
        candidates: list = []
        table, score = match_table(release, file_id, pages, bbox, ctx.cfg["match_min_overlap"], candidates)
        tables = [table] if table else []
        result["matched"]["overlap"] = None if score is None else round(score, 4)
        result["matched"]["candidates"] = candidates
    else:
        tables = list(release.tables_on.get((file_id, pages[0]), []))
    preds = [pred_table(t, pages)[0] for t in tables]
    cells = [{k: v for k, v in c.items()} for c in truth["cells"]]
    metrics = em.keyed_cell_scores(cells, preds, ctx.cfg, truth.get("key_column_index"))
    result["metrics"] = metrics
    result["matched"]["table_ids"] = [t["table_id"] for t in tables]
    if not tables:
        result["reason"] = "TABLE_NOT_FOUND"
    good = metrics["exact"]["value"]
    result["defective"] = not tables or good is None or good < 1
    used = {metrics["cells"][i]["where"]["table"] for i in range(len(cells)) if metrics["cells"][i]["where"]}
    chunks = [c for i in sorted(used) for c in release.chunks_of_table.get(tables[i]["table_id"], [])
              if set(c.get("pages") or [c.get("page")]) & set(pages)]
    result["flagged_review"] = any_review(chunks)
    result["actual_reader"] = table_reader([tables[i] for i in sorted(used)] or tables, pages, release)


def score_phrases(case, truth, release, file_id, pages, ctx, result):
    found = found_with_sections = total = 0
    per_page, missing, missing_with_sections, chunks_all = [], [], [], []
    for block in truth["phrases"]:
        page = block["page"]
        chunks = release.chunks_on.get((file_id, page), [])
        chunks_all += chunks
        hay = [c.get("text") or "" for c in chunks]
        hay += [f"{fld.get('key') or ''} {fld.get('value') or ''}" for f in release.forms_on.get((file_id, page), [])
                for fld in f.get("fields") or []]
        recall = em.phrase_recall(block["phrases"], "\n".join(hay))
        sec_hay = list(hay) + [c.get("section") or "" for c in chunks] + [" ".join(c.get("section_path") or ()) for c in chunks]
        recall_sec = em.phrase_recall(block["phrases"], "\n".join(sec_hay))
        found += recall["numerator"]
        found_with_sections += recall_sec["numerator"]
        total += recall["denominator"]
        missing += [{"page": page, "phrase": p} for p in recall["missing"]]
        missing_with_sections += [{"page": page, "phrase": p} for p in recall_sec["missing"]]
        per_page.append({"page": page, "found": recall["numerator"], "found_with_sections": recall_sec["numerator"],
                         "phrases": recall["denominator"]})
    result["metrics"] = {"recall": em.rate(found, total, "no_phrases"),
                         "recall_with_sections": em.rate(found_with_sections, total, "no_phrases"),
                         "pages": per_page, "missing": missing, "missing_with_sections": missing_with_sections}
    result["defective"] = found < total
    result["flagged_review"] = any_review(chunks_all)
    result["matched"] = {"chunk_count": len(chunks_all)}
    if chunks_all:
        result["actual_reader"] = "ocr" if all(release.page_mode(file_id, p) == "ocr" for p in pages) else "docling"


# --------------------------------------------------------------------------------------------------- aggregation
def _add_rate(acc: dict, name: str, k: int, n: int) -> None:
    entry = acc.setdefault(name, [0, 0])
    entry[0] += k
    entry[1] += n


def aggregate(results: list[dict], z: float) -> list[dict]:
    rows: dict[tuple, dict] = {}
    for r in results:
        if not r["counted"]:
            continue
        key = (r["group"], r["cohort"], r["stratum"], r["verification_status"], r["reference_source"])
        row = rows.setdefault(key, {"group": key[0], "cohort": key[1], "stratum": key[2],
                                    "verification_status": key[3], "reference_source": key[4],
                                    "basis": basis_label(key[3], key[4]), "total": 0, "evaluated": 0,
                                    "not_evaluated": Counter(), "rates": {}, "token": [0, 0, 0],
                                    "kv_exact": [0, 0, 0], "kv_norm": [0, 0, 0]})
        row["total"] += 1
        if r["status"] != "EVALUATED":
            row["not_evaluated"][r["reason"]] += 1
            continue
        row["evaluated"] += 1
        m, acc = r["metrics"], row["rates"]
        if r["kind"] == "table_grid":
            _add_rate(acc, "dim_exact", int(m["dimension"]["exact"]), 1)
            h = m["header_alignment"]
            if h["denominator"]:
                _add_rate(acc, "header", h["numerator"], h["denominator"])
            _add_rate(acc, "numeric_exact", m["numeric"]["exact"]["numerator"], m["numeric"]["exact"]["denominator"])
            t = m["cell_token_f1"]
            row["token"] = [a + b for a, b in zip(row["token"], (t["overlap"], t["gold_tokens"], t["pred_tokens"]))]
            _add_rate(acc, "row_drop", m["record_drop"]["numerator"], m["record_drop"]["denominator"])
        elif r["kind"] == "keyed_cells":
            _add_rate(acc, "keyed_exact", m["exact"]["numerator"], m["exact"]["denominator"])
            _add_rate(acc, "numeric_exact", m["numeric_exact"]["numerator"], m["numeric_exact"]["denominator"])
        elif r["kind"] == "form_kv":
            for name in ("exact", "normalised"):
                slot = "kv_exact" if name == "exact" else "kv_norm"
                row[slot] = [a + b for a, b in zip(row[slot], (m[name]["matched"], m[name]["gold"], m[name]["pred"]))]
        elif r["kind"] == "page_phrases":
            _add_rate(acc, "phrase_recall", m["recall"]["numerator"], m["recall"]["denominator"])
        elif r["kind"] == "table_join":
            _add_rate(acc, "join_correct", int(m["correct"]), 1)
    out = []
    for key in sorted(rows):
        row = rows[key]
        metrics = {}
        for name, (k, n) in sorted(row.pop("rates").items()):
            metrics[name] = dict(em.rate(k, n), wilson=em.wilson(k, n, z))
        overlap, gold_t, pred_t = row.pop("token")
        if gold_t or pred_t:
            metrics["cell_token_f1"] = em.token_f1(overlap, gold_t, pred_t)
        for slot in ("kv_exact", "kv_norm"):
            matched, gold_n, pred_n = row.pop(slot)
            if gold_n:
                precision = em.rate(matched, pred_n, "no_pred_pairs")
                recall = em.rate(matched, gold_n, "no_gold_pairs")
                metrics[slot + "_f1"] = {"matched": matched, "gold": gold_n, "pred": pred_n, "precision": precision,
                                         "recall": recall, "f1": em.f1(precision["value"], recall["value"])}
        row["metrics"] = metrics
        row["not_evaluated"] = dict(sorted(row["not_evaluated"].items()))
        out.append(row)
    return out


# --------------------------------------------------------------------------------------------- release-level parts
def _empty_page_explanations(release: Release, empty: list[dict], ledger_pages: dict | None, raw: Path | None,
                             cfg: dict) -> tuple[dict | None, str]:
    if ledger_pages is None and raw is None:
        return None, "NOT EVALUATED (no --qa-ledger and no --raw)"
    explanations: dict[tuple[str, int], str | None] = {}
    files = {f["file_id"]: f for f in release.files}
    for item in empty:
        key = (item["file_id"], item["page"])
        reason = None
        if ledger_pages is not None:
            codes = ledger_pages.get(key, set())
            if "PAGE_EMPTY_EXPLAINED_BY_EXCLUSION" in codes:
                reason = "qa_ledger:PAGE_EMPTY_EXPLAINED_BY_EXCLUSION"
        if reason is None and raw is not None:
            words = raw_word_count(raw, files.get(item["file_id"], {}), item["page"])
            if words is not None and words < cfg["min_page_words"]:
                reason = f"raw_text_layer_words:{words}<{cfg['min_page_words']}"
        explanations[key] = reason
    basis = "+".join(b for b, used in (("qa_ledger", ledger_pages is not None), ("raw_text_layer", raw is not None)) if used)
    return explanations, basis


_RAW_CACHE: dict[tuple[str, str], Path | None] = {}


def raw_pdf_path(raw: Path, file_row: dict) -> Path | None:
    name, sha = file_row.get("original_name"), file_row.get("sha256")
    if not name or not sha:
        return None
    key = (str(raw), sha)
    if key not in _RAW_CACHE:
        found = None
        for candidate in sorted(Path(raw).rglob(name)):
            if sha256_file(candidate) == sha:
                found = candidate
                break
        _RAW_CACHE[key] = found
    return _RAW_CACHE[key]


def raw_word_count(raw: Path, file_row: dict, page: int) -> int | None:
    pdf = raw_pdf_path(raw, file_row)
    if pdf is None:
        return None
    from . import text_layer

    return len(text_layer.source_page(pdf, page)["words"])


def provenance_checks(release: Release) -> dict:
    """Gate (d): chunk pages exist; chunk regions, table parts and form key/value boxes inside the displayed page."""
    from .k1_validate import TOLERANCE

    file_pages = defaultdict(set)
    for page in release.pages:
        file_pages[page["file_id"]].add(page["page"])
    violations = []
    chunk_ok = chunk_total = box_ok = box_total = 0

    def inside(file_id, page, bbox):
        row = release.page_row.get((file_id, page))
        if row is None or not bbox:
            return False
        left, top, right, bottom = bbox
        return 0 <= left <= right <= row["width"] + TOLERANCE and 0 <= top <= bottom <= row["height"] + TOLERANCE

    def check(kind, ident, file_id, page, bbox):
        nonlocal box_ok, box_total
        box_total += 1
        if inside(file_id, page, bbox):
            box_ok += 1
        elif len(violations) < 20:
            violations.append({"kind": kind, "id": ident, "page": page, "bbox": bbox})

    for chunk in release.chunks:
        chunk_total += 1
        pages = chunk.get("pages") or [chunk.get("page")]
        if all(p in file_pages[chunk["file_id"]] for p in pages):
            chunk_ok += 1
        elif len(violations) < 20:
            violations.append({"kind": "chunk_page", "id": chunk["chunk_id"], "pages": pages})
        for region in chunk.get("regions") or []:
            check("chunk_region", chunk["chunk_id"], chunk["file_id"], region.get("page"), region.get("bbox"))
    for table in release.tables:
        for part in table.get("parts") or []:
            check("table_part", table["table_id"], table["file_id"], part.get("page"), part.get("bbox"))
    for form in release.forms:
        for index, field in enumerate(form.get("fields") or []):
            for name in ("key_bbox", "value_bbox"):
                if field.get(name):
                    check(f"form_{name}", f"{form['form_id']}#{index}", form["file_id"], form["page"], field[name])
    return {"chunk_page_valid": em.rate(chunk_ok, chunk_total, "no_chunks"),
            "bbox_in_bounds": em.rate(box_ok, box_total, "no_boxes"),
            "frame": "displayed physical page, top-left origin (K1 v1 frame)", "tolerance": TOLERANCE,
            "violations_first_20": violations}


def forms_fallback(release: Release) -> dict:
    """Gate (c) fallback part: every unverified form is generic with review chunks, never verified."""
    unverified = [f for f in release.forms if not f.get("verified")]
    good, bad = 0, []
    for form in unverified:
        chunks = release.chunks_of_form.get(form["form_id"], [])
        if form.get("method") == "generic" and chunks and all(c.get("quality") == "review" for c in chunks):
            good += 1
        elif len(bad) < 20:
            bad.append({"form_id": form["form_id"], "method": form.get("method"),
                        "chunk_quality": sorted({c.get("quality") for c in chunks})})
    return {"forms": len(release.forms), "unverified": len(unverified),
            "fallback_ok": em.rate(good, len(unverified), "no_unverified_forms"), "violations_first_20": bad}


def _record_pages_for_e1(record: dict) -> list[int]:
    pages = set(record.get("pages") or [])
    pages.update(r["page"] for r in record.get("regions") or () if r.get("page") is not None)
    pages.update(p["page"] for p in record.get("parts") or () if p.get("page") is not None)
    if record.get("page") is not None:
        pages.add(record["page"])
    return sorted(pages)


def _rotated_source_rate(release: Release, caveats: dict, raw: Path | None) -> dict:
    pdf_signals = (caveats.get("inputs") or {}).get("pdf_signals")
    if pdf_signals != "evaluated":
        return {"status": "NOT MEASURED", "reason": f"inputs.pdf_signals={pdf_signals}"}
    if raw is None:
        return {"status": "NOT MEASURED", "reason": "no --raw directory provided"}
    from . import text_layer

    rotated_pages: set[tuple[str, int]] = set()
    by_file: dict[str, list[dict]] = defaultdict(list)
    for page_row in release.pages:
        by_file[page_row["file_id"]].append(page_row)
    for file_row in release.files:
        pdf = raw_pdf_path(raw, file_row)
        if pdf is None:
            return {"status": "NOT MEASURED", "reason": f"source PDF absent for {file_row.get('file_id')}"}
        fid = file_row["file_id"]
        with text_layer.source_document_cache(pdf):
            for page_row in by_file.get(fid, ()):
                if page_row.get("mode") == "ocr":
                    continue
                turn = text_layer.source_page(pdf, page_row["page"], upright=True).get("upright_turn")
                if turn not in (0, None):
                    rotated_pages.add((fid, page_row["page"]))
    record_tags: dict[tuple[str, str], set[str]] = defaultdict(set)
    for row in caveats.get("rows", ()):
        rtype = row.get("record_type")
        rid = row.get("record_id") or row.get("chunk_id") or row.get("table_id") or row.get("form_id")
        if rtype and rid:
            for item in row.get("caveats") or ():
                record_tags[(rtype, rid)].add(item.get("tag"))
    expected: list[tuple[str, str]] = []
    for rtype, records, id_key in (("table", release.tables, "table_id"), ("form", release.forms, "form_id"),
                                   ("chunk", release.chunks, "chunk_id")):
        for rec in records:
            if any((rec["file_id"], p) in rotated_pages for p in _record_pages_for_e1(rec)):
                expected.append((rtype, rec[id_key]))
    hit = sum("rotated_source" in record_tags.get(key, set()) for key in expected)
    return em.rate(hit, len(expected), "no_rotated_records")


def uncertainty_routing(release: Release, cfg: dict, caveats: dict | None, caveat_status: str,
                        raw: Path | None = None) -> dict:
    """Gates (e1)-(e3) parts that the release alone (and verified caveat sidecars) can measure."""
    pattern = re.compile(cfg.get("truncation_line_pattern", r"(?i)^\s*\d+\s+records?\s+not\s+printed\s*$"))
    ocr_chunks = [c for c in release.chunks if c.get("ocr")
                  or any(release.page_mode(c["file_id"], p) in ("ocr", "hybrid") for p in c.get("pages") or [c.get("page")])]
    truncated = [c for c in release.chunks if any(pattern.match(line) for line in (c.get("text") or "").splitlines())]
    flagged_pages = {k for k, row in release.page_row.items() if row.get("status") not in (None, "ok")}
    on_flagged = [c for c in release.chunks if any((c["file_id"], p) in flagged_pages for p in c.get("pages") or [c.get("page")])]
    result = {
        "e3_ocr_origin_review": em.rate(sum(c.get("quality") == "review" for c in ocr_chunks), len(ocr_chunks),
                                        "no_ocr_chunks"),
        "e3_truncated_review": em.rate(sum(c.get("quality") == "review" for c in truncated), len(truncated),
                                       "no_truncated_chunks"),
        "e2_flagged_pages": len(flagged_pages),
        "e2_review_on_flagged_pages": em.rate(sum(c.get("quality") == "review" for c in on_flagged), len(on_flagged),
                                              "vacuous_no_flagged_pages"),
        "caveat_sidecar": caveat_status}
    if caveats is None:
        result["e1"] = {"status": "NOT MEASURED", "reason": caveat_status}
        return result
    tags = defaultdict(set)
    for row in caveats.get("rows", []):
        for caveat in row.get("caveats") or []:
            tags[row.get("chunk_id") or row.get("record_id")].add(caveat.get("tag"))
    review_chunks = [c for c in release.chunks if c.get("quality") == "review"]
    checks = {"ocr_unverified": ocr_chunks, "truncated_source_print": truncated, "quality_review": review_chunks}
    e1 = {}
    for tag, chunks in checks.items():
        e1[tag] = em.rate(sum(tag in tags.get(c["chunk_id"], set()) for c in chunks), len(chunks), "no_records")
    e1["rotated_source"] = _rotated_source_rate(release, caveats, raw)
    result["e1"] = e1
    return result


# -------------------------------------------------------------------------------------------------- QA and judges
def ledger_index(ledger: dict) -> tuple[dict, dict]:
    pages, tables = {}, {}
    for document in ledger.get("documents", []):
        for page in document.get("pages", []):
            pages[(document["file_id"], page["page"])] = page.get("signals") or []
        for table in document.get("tables", []):
            tables[table["table_id"]] = table.get("signals") or []
    return pages, tables


def load_ledger(path: Path, release: Release) -> tuple[dict | None, str]:
    ledger = load_json(path, "qa ledger")
    link = ledger.get("link") or {}
    if (link.get("sha256sums_sha256") != release.sha256sums_sha256
            or link.get("manifest_identity") != release.manifest.get("identity")):
        return None, "ledger_mismatch"
    return ledger, "linked"


def load_judges(paths: list[Path], gold: dict, case_ids: set[str]) -> list[dict]:
    judges = []
    for path in paths:
        judge = load_json(path, "judge")
        validate_schema(judge, SCHEMA_JUDGE, f"judge {path}")
        verdicts = {}
        for index, verdict in enumerate(judge["verdicts"]):
            if verdict["case_id"] not in case_ids:
                raise InputError(f"judge {path}: /verdicts/{index}: unknown case_id {verdict['case_id']!r}")
            if verdict["case_id"] in verdicts:
                raise InputError(f"judge {path}: /verdicts/{index}: duplicate case_id {verdict['case_id']!r}")
            verdicts[verdict["case_id"]] = verdict["verdict"]
        warnings = []
        if judge["gold"]["sha256"] != gold["_sha256"]:
            warnings.append("gold_mismatch")
        if judge["judge"]["kind"] == "model" and judge["judge"].get("params_b", 0) > 8:
            warnings.append("over_local_budget")
        judges.append({"name": judge["judge"]["name"], "kind": judge["judge"]["kind"], "file": str(path),
                       "verdicts": verdicts, "warnings": warnings})
    return judges


def calibration_rows(name: str, labels: dict[str, bool | None], results: list[dict], excluded: str | None) -> list[dict]:
    rows = []
    for status in ("human_verified", "silver_reference"):
        cases = [r for r in results if r["counted"] and r["status"] == "EVALUATED" and r["verification_status"] == status]
        row = {"judge": name, "verification_status": status,
               "label": "calibration vs human gold" if status == "human_verified" else "calibration vs silver reference"}
        if excluded:
            row.update(status="EXCLUDED", reason=excluded)
        elif status == "human_verified" and not cases:
            row.update(status=NO_HUMAN)
        else:
            row.update(status="computed", result=em.binary_calibration((r["defective"], labels.get(r["case_id"]))
                                                                       for r in cases))
        rows.append(row)
    return rows


# --------------------------------------------------------------------------------------------------------- gates
def gate_metrics(report: dict) -> dict:
    metrics: dict[str, Any] = {}
    first = report["releases"][0]["report_key"] if report["releases"] else None
    comp = report["completeness"].get(first, {}) if first else {}
    metrics["completeness.page_count_gap"] = comp.get("page_count_gap")
    metrics["completeness.held_back"] = comp.get("held_back")
    metrics["completeness.silent_empty_pages"] = comp.get("silent_empty_pages")
    metrics["completeness.gold_record_drops.silent_cases"] = (comp.get("gold_record_drops") or {}).get("silent_cases")
    prov = report["provenance"].get(first, {}) if first else {}
    for name in ("chunk_page_valid", "bbox_in_bounds"):
        metrics[f"provenance.{name}"] = (prov.get(name) or {}).get("value")
    metrics["forms.fallback_ok"] = ((report["forms_fallback"].get(first) or {}).get("fallback_ok") or {}).get("value")
    unc = report["uncertainty"].get(first, {}) if first else {}
    metrics["uncertainty.e3_ocr_origin_review"] = (unc.get("e3_ocr_origin_review") or {}).get("value")
    metrics["uncertainty.e2_review_on_flagged_pages"] = (unc.get("e2_review_on_flagged_pages") or {}).get("value")
    e1 = unc.get("e1") if isinstance(unc.get("e1"), dict) else {}
    for tag in ("ocr_unverified", "truncated_source_print", "quality_review", "rotated_source"):
        item = e1.get(tag)
        if isinstance(item, dict) and item.get("value") is not None:
            metrics[f"uncertainty.e1.{tag}"] = item["value"]
    metrics["triage.all.recall"] = report["triage"]["all"]["recall"]["value"]
    metrics["triage.all.precision"] = report["triage"]["all"]["precision"]["value"]
    metrics["triage.human_verified.recall"] = report["triage"]["human_verified"]["recall"]["value"]
    combined: dict[tuple[str, str, str], list[int]] = {}
    f1_combined: dict[tuple[str, str, str], list[int]] = {}
    for row in report["aggregates"]:
        for name, value in row["metrics"].items():
            if not isinstance(value, dict):
                continue
            if "numerator" in value and value.get("denominator") is not None:
                slot = combined.setdefault((row["group"], row["stratum"], name), [0, 0])
                slot[0] += value["numerator"]
                slot[1] += value["denominator"]
            elif "matched" in value and value.get("gold") is not None and value.get("pred") is not None:
                slot = f1_combined.setdefault((row["group"], row["stratum"], name), [0, 0])
                slot[0] += 2 * value["matched"]
                slot[1] += value["gold"] + value["pred"]
    for (group, stratum, name), (k, n) in sorted(combined.items()):
        metrics[f"agg.{group}.{stratum}.{name}"] = Fraction(k, n) if n else None
    for (group, stratum, name), (num, den) in sorted(f1_combined.items()):
        metrics[f"agg.{group}.{stratum}.{name}"] = Fraction(num, den) if den else None
    return metrics


def evaluate_gates(path: Path, metrics: dict) -> tuple[list[dict], bool]:
    gates = load_json(path, "gates")
    validate_schema(gates, SCHEMA_GATES, f"gates {path}")
    ops = {">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b, "==": lambda a, b: a == b, ">": lambda a, b: a > b,
           "<": lambda a, b: a < b}
    rows, failed = [], False
    for gate in gates["gates"]:
        value = metrics.get(gate["metric"])
        if value is None:
            status = "NOT MEASURED"
        else:
            met = ops[gate["comparator"]](Fraction(value), Fraction(str(gate["threshold"])))
            status = "MET (measured)" if met else "NOT MET (measured)"
            failed |= gate["blocking"] and not met
        rows.append({"id": gate["id"], "metric": gate["metric"], "comparator": gate["comparator"],
                     "threshold": gate["threshold"], "blocking": gate["blocking"], "basis": gate["basis"],
                     "value": value, "status": status})
    return rows, failed


# --------------------------------------------------------------------------------------------------------- report
def jsonable(value: Any) -> Any:
    if isinstance(value, Fraction):
        return round(float(value), 4)
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(jsonable(v) for v in value)
    return value


def environment() -> dict:
    versions = {}
    for name in ("docling", "docling-core", "pypdfium2"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    return {"python": platform.python_version(), **versions}


def _normalize_paths(value: Path | list[Path] | tuple[Path, ...] | None) -> list[Path]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [Path(p) for p in value if p is not None]
    return [Path(value)]


def evaluate(gold_path: Path, release_paths: list[tuple[Path, str]], *, cfg_path: Path | None = None,
             qa_ledger: Path | list[Path] | None = None, sidecars: Path | list[Path] | None = None,
             judges: list[Path] = (), raw: Path | None = None, overlays: list[Path] = (),
             gates: Path | None = None, command: str = "") -> tuple[dict, str, bool]:
    """Run the whole evaluation. Returns (report, markdown, gates_failed)."""
    cfg = load_config(cfg_path)
    gold = load_gold(gold_path)
    cases = list(gold["cases"])
    for overlay in overlays:
        cases += load_overlay(overlay, gold)
    releases = [Release(path, given) for path, given in release_paths]
    if not releases:
        raise InputError("at least one --release is required")
    # Releases exported with the same profile can share a manifest identity.
    seen_keys = set()
    for index, release in enumerate(releases, 1):
        if release.report_key in seen_keys:
            release.report_key = f"{release.report_key}-{index}"
        seen_keys.add(release.report_key)
    judge_files = load_judges(list(judges), gold, {c["case_id"] for c in cases})

    ledger_paths = _normalize_paths(qa_ledger)
    sidecar_paths = _normalize_paths(sidecars)
    if not sidecar_paths and ledger_paths:
        sidecar_paths = [p.parent for p in ledger_paths]

    ledgers_by_key: dict[str, tuple[dict | None, str, dict | None, dict | None, dict]] = {}
    for index, rel in enumerate(releases):
        matched_ledger, status = None, "not given"
        for lpath in ledger_paths:
            cand, cstatus = load_ledger(lpath, rel)
            if cand is not None:
                matched_ledger, status = cand, cstatus
                break
            if index == 0 and status == "not given":
                status = cstatus
        if matched_ledger is not None:
            p_idx, t_idx = ledger_index(matched_ledger)
            ledgers_by_key[rel.report_key] = (matched_ledger, status, {k: {s.get("code") for s in v} for k, v in p_idx.items()},
                                              t_idx, p_idx)
        else:
            ledgers_by_key[rel.report_key] = (None, status, None, None, {})

    caveats_by_key: dict[str, tuple[dict | None, str]] = {}
    used_sidecars: set[int] = set()
    for index, rel in enumerate(releases):
        if not sidecar_paths:
            caveats_by_key[rel.report_key] = (load_caveats(None, rel) if index == 0
                                              else (None, "NOT_EVALUATED: sidecars not requested"))
            continue
        matched_cav, cstatus = None, "UNUSED: sidecar consumer check failed"
        for s_idx, spath in enumerate(sidecar_paths):
            if s_idx in used_sidecars:
                continue
            cand, cand_status = load_caveats(spath, rel)
            if cand is not None:
                matched_cav, cstatus = cand, cand_status
                used_sidecars.add(s_idx)
                break
            cstatus = cand_status
        if matched_cav is None and index > 0 and len(sidecar_paths) == 1 and 0 in used_sidecars:
            cstatus = "sidecars apply to the first release only"
        caveats_by_key[rel.report_key] = (matched_cav, cstatus)

    first_key = releases[0].report_key
    ledger, ledger_status, _, _, _ = ledgers_by_key[first_key]
    _, caveat_status = caveats_by_key[first_key]

    refs = References({c["case_id"]: c for c in cases})
    ctx = Context(gold, releases, cfg, refs, ledger)
    results = [evaluate_case(case, ctx) for case in sorted(cases, key=lambda c: c["case_id"])]
    for rel in releases:
        rel_cav, _ = caveats_by_key[rel.report_key]
        if rel_cav:
            mark_source_grid_reviews(results, cases, gold, rel, rel_cav["rows"])

    # Judges: the QA sidecar (when at least one ledger link matches) and offline judge files.
    judge_rows, judge_labels = [], {}
    rel_by_key = {rel.report_key: rel for rel in releases}
    if any(ledgers_by_key[rel.report_key][0] is not None for rel in releases):
        severities = set(cfg["flag_severities"])
        labels = {}
        by_id = {c["case_id"]: c for c in cases}
        for r in results:
            if r["status"] != "EVALUATED":
                continue
            case = by_id[r["case_id"]]
            rel = rel_by_key.get(r["release"])
            rel_ledger, _, _, rel_tables, rel_page_signals = ledgers_by_key.get(r["release"], (None, "", None, None, {}))
            file_id = rel.by_sha.get(gold["sources"][case["source_key"]]["sha256"], {}).get("file_id") if rel else None
            if rel_ledger is None or file_id is None:
                labels[r["case_id"]] = None
                continue
            if r["kind"] in ("table_grid", "keyed_cells", "table_join"):
                ids = r["matched"].get("table_ids") or ([r["matched"].get("table_id")] if r["matched"].get("table_id") else [])
                signals = [s for t in ids for s in (rel_tables or {}).get(t, [])]
            else:
                signals = [s for p in case["page_numbers"] for s in rel_page_signals.get((file_id, p), [])]
            labels[r["case_id"]] = any(s.get("severity") in severities for s in signals)
        judge_labels["qa_sidecar"] = labels
        judge_rows += calibration_rows("qa_sidecar", labels, results, None)
    else:
        judge_rows.append({"judge": "qa_sidecar", "status": "NOT EVALUATED", "reason": ledger_status})
    for judge in judge_files:
        labels = {cid: {"defective": True, "ok": False}.get(judge["verdicts"].get(cid)) for cid in
                  (r["case_id"] for r in results)}
        excluded = "gold_mismatch" if "gold_mismatch" in judge["warnings"] else None
        rows = calibration_rows(judge["name"], labels, results, excluded)
        for row in rows:
            row["warnings"] = judge["warnings"]
        judge_rows += rows

    counted_eval = [r for r in results if r["counted"] and r["status"] == "EVALUATED"]
    triage = {"all": em.triage((r["defective"], r["flagged_review"]) for r in counted_eval)}
    for status in ("human_verified", "silver_reference"):
        triage[status] = em.triage((r["defective"], r["flagged_review"]) for r in counted_eval
                                   if r["verification_status"] == status)
    triage["human_verified"]["label"] = NO_HUMAN if triage["human_verified"]["n"] == 0 else "vs human gold"
    triage["silver_reference"]["label"] = "vs silver reference"

    completeness, provenance, fallback, uncertainty, validators = {}, {}, {}, {}, {}
    for release in releases:
        key = release.report_key
        release_caveats, rel_caveat_status = caveats_by_key[key]
        _, _, rel_ledger_pages, _, _ = ledgers_by_key[key]
        validators[key] = release.validator()
        base = em.completeness(release.files, release.pages, release.chunks, {})
        explanations, basis = _empty_page_explanations(release, base["empty_page_list"],
                                                       rel_ledger_pages, raw, cfg)
        comp = em.completeness(release.files, release.pages, release.chunks, explanations)
        comp["explanation_basis"] = basis
        comp["held_back"] = len(release.manifest.get("held_back") or [])
        drops = [r for r in counted_eval if r["kind"] == "table_grid" and r["release"] == key
                 and r["metrics"]["record_drop"]["numerator"] > 0]
        comp["gold_record_drops"] = {"cases": len(drops), "rows": sum(r["metrics"]["record_drop"]["numerator"] for r in drops),
                                     "silent_cases": sum(1 for r in drops if not r["flagged_review"]),
                                     "caveat_part": "NOT EVALUATED (needs verified provenance caveats)" if release_caveats is None
                                     else "verified source-grid caveats matched by document, page and region"}
        completeness[key] = comp
        provenance[key] = provenance_checks(release)
        fallback[key] = forms_fallback(release)
        uncertainty[key] = uncertainty_routing(release, cfg, release_caveats, rel_caveat_status, raw=raw)

    coverage: dict[str, Any] = {"total": len(results), "evaluated": sum(r["status"] == "EVALUATED" for r in results),
                                "not_in_release": sum(r["status"] == "NOT_IN_RELEASE" for r in results),
                                "not_evaluated": dict(sorted(Counter(r["reason"] for r in results
                                                                     if r["status"] == "NOT_EVALUATED").items()))}
    for name in ("stratum", "group"):
        table: dict[str, Counter] = defaultdict(Counter)
        for r in results:
            table[r[name]][r["status"]] += 1
        coverage[f"by_{name}"] = {k: dict(sorted(v.items())) for k, v in sorted(table.items())}
    not_evaluated = []
    for stratum in STRATA:
        if not any(r["stratum"] == stratum and r["status"] == "EVALUATED" and r["counted"] for r in results):
            reasons = Counter(r["reason"] for r in results if r["stratum"] == stratum)
            not_evaluated.append({"stratum": stratum, "reasons": dict(sorted(reasons.items())) or {"no_cases": 0},
                                  "manifest_status": gold["strata"].get(stratum, {}).get("status")})
    non_exact = []
    for r in counted_eval:
        if r["kind"] == "table_grid":
            non_exact += [dict(o, case_id=r["case_id"]) for o in r["metrics"]["numeric"]["non_exact"]]
        elif r["kind"] == "keyed_cells":
            non_exact += [{"case_id": r["case_id"], "row_key": c["row_key"], "column": c["column"], "gold": c["gold"],
                           "pred": c["pred"], "outcome": c["outcome"]} for c in r["metrics"]["cells"]
                          if c["outcome"] not in ("exact", "masked_ok", "text_mismatch")
                          and em.parse_number(c["gold"], cfg) is not None]
    report = {
        "schema_version": "track_a_eval_report/1",
        "gold": {"name": gold["name"], "sha256": gold["_sha256"], "path": str(gold_path)},
        "owner_decisions": gold.get("owner_decisions", []),
        "releases": [{"identity": r.identity, "sha256sums_sha256": r.sha256sums_sha256, "path": r.given,
                      "report_key": r.report_key, "k1_validate": validators[r.report_key],
                      "package_status": "PACKAGE_INVALID" if validators[r.report_key]["status"] != "pass" else "valid"}
                     for r in releases],
        "environment": environment(), "command": command, "config": {"path": str(cfg_path or DEFAULT_CONFIG.relative_to(REPO)),
                                                                     "sha256": sha256_lf(Path(cfg_path or DEFAULT_CONFIG))},
        "qa_ledger": {"path": None if qa_ledger is None else str(qa_ledger), "status": ledger_status},
        "sidecars": caveat_status,
        "coverage": coverage, "cases": results, "aggregates": aggregate(results, cfg.get("wilson_z", 1.96)),
        "completeness": completeness, "provenance": provenance, "forms_fallback": fallback,
        "uncertainty": uncertainty, "triage": triage, "judges": judge_rows,
        "linked_evaluations": [dict(l, aggregated=False) for l in gold.get("linked_evaluations", [])],
        "duplicates": gold.get("duplicates", []), "not_evaluated": not_evaluated,
        "k1_reader_changed": [{"case_id": r["case_id"], "actual_reader": r["actual_reader"],
                               "reference_source": r["reference_source"],
                               "manifest_reference_source": r["reference_source_manifest"]}
                              for r in results if r["k1_reader_changed"]],
        "non_exact_numeric": {"total": len(non_exact), "first": non_exact[:cfg.get("max_listed_outcomes", 50)]},
        "limitations": [LIMITATION,
                        "All local and demo cases are design_set (seen during Track A design); no generalisation claim.",
                        "silver_reference rows measure agreement with AI-assisted or curator references, not verified truth."],
    }
    report["gate_metrics"] = gate_metrics(report)
    failed = False
    report["gates"] = None
    if gates is not None:
        report["gates"], failed = evaluate_gates(gates, report["gate_metrics"])
    report = jsonable(report)
    return report, render_markdown(report), failed


def mark_source_grid_reviews(results: list[dict], cases: list[dict], gold: dict, release: Release,
                             rows: list[dict]) -> None:
    gaps = defaultdict(list)
    for row in rows:
        for item in row["caveats"]:
            if item["tag"] == "unclaimed_source_grid":
                evidence = item["evidence"]
                gaps[row["file_id"], evidence["page"]].append(evidence["bbox"])
    by_id = {case["case_id"]: case for case in cases}
    for result in results:
        if (result["status"] != "EVALUATED" or result["release"] != release.report_key
                or result["kind"] not in ("table_grid", "keyed_cells", "table_join")):
            continue
        case = by_id[result["case_id"]]
        fid = release.by_sha[gold["sources"][case["source_key"]]["sha256"]]["file_id"]
        first, *rest = case["page_numbers"]
        box = case.get("bbox")
        if (any(box is None or overlap_over_smaller(box, gap) > 0.5 for gap in gaps[fid, first])
                or any(gaps[fid, page] for page in rest)):
            result["flagged_review"] = True


def load_caveats(directory: Path | None, release: Release) -> tuple[dict | None, str]:
    """Verified sidecars only (consumer rule, design 1.2); the loader is imported lazily (addendum B-3)."""
    if directory is None:
        return None, "NOT_EVALUATED: sidecars not requested"
    try:
        from .sidecars import load_verified_sidecars
    except ImportError:
        return None, "NOT_EVALUATED: sidecar consumer unavailable"
    loaded = load_verified_sidecars(release.path, Path(directory))
    if loaded is None:
        return None, "UNUSED: sidecar consumer check failed"
    files = loaded.get("files") or {}  # shape of sidecars.load_verified_sidecars: {"manifest", "files": {name: rows}}
    rows = files.get("provenance_caveats.jsonl")
    manifest = loaded.get("manifest") or {}
    if rows is None:
        return None, "NOT_EVALUATED: verified sidecars hold no provenance_caveats"
    return {"rows": rows, "inputs": manifest.get("inputs") or {}}, "VERIFIED: provenance caveats loaded"


# ------------------------------------------------------------------------------------------------------- markdown
def fmt_rate(metric: dict | None) -> str:
    if not metric:
        return "-"
    if "f1" in metric and isinstance(metric["f1"], dict):
        value = metric["f1"]["value"]
        return (f"{value * 100:.1f}% ({metric['matched']}/{metric['gold']} gold, {metric['pred']} pred)"
                if value is not None else f"- ({metric['f1']['reason']})")
    if "overlap" in metric:
        return f"{metric['value'] * 100:.1f}%" if metric.get("value") is not None else f"- ({metric.get('reason')})"
    k, n, value = metric.get("numerator"), metric.get("denominator"), metric.get("value")
    if not n:
        return "-"
    w = metric.get("wilson") or {}
    interval = f" [{w['low'] * 100:.1f}-{w['high'] * 100:.1f}]" if w.get("low") is not None else ""
    return f"{k}/{n} = {value * 100:.1f}%{interval}"


COLUMNS = [("dim_exact", "Dim exact"), ("header", "Header acc"), ("numeric_exact", "Numeric exact"),
           ("cell_token_f1", "Cell token F1"), ("kv_exact_f1", "KV exact F1"), ("kv_norm_f1", "KV norm F1"),
           ("keyed_exact", "Keyed cells exact"), ("phrase_recall", "Phrase recall"), ("join_correct", "Join correct"),
           ("row_drop", "Row drop")]


def render_markdown(report: dict) -> str:
    lines = [f"# Track A ingestion evaluation: {report['gold']['name']} (gold sha256 {report['gold']['sha256'][:12]})", ""]
    for release in report["releases"]:
        v = release["k1_validate"]
        lines.append(f"- Release `{release['path']}` identity `{release['identity'][:12]}`, k1_validate "
                     f"{v['status']} ({v['error_count']} errors), {release['package_status']}")
    lines += [f"- QA ledger: {report['qa_ledger']['status']}; sidecars: {report['sidecars']}"]
    for decision in report["owner_decisions"]:
        lines.append(f"- Owner decision: {decision}")
    lines += ["", "Basis wording: plain 'accuracy' only for human_verified + human_render rows; silver rows say "
              "'vs silver reference'. Values: k/n = rate [Wilson 95% interval].", ""]
    header = "| Group | Cohort | Stratum | Verification | Basis | Cases eval/total | " + " | ".join(c[1] for c in COLUMNS) + " |"
    sep = "|" + "---|" * (6 + len(COLUMNS))
    for group in GROUPS:
        rows = [r for r in report["aggregates"] if r["group"] == group]
        lines += [f"## {group}", "", header, sep]
        if not rows:
            lines.append(f"| {group} | - | - | - | - | 0/0 | " + " | ".join("-" for _ in COLUMNS) + " |")
        for row in rows:
            cells = []
            if row["evaluated"] == 0:
                reasons = ", ".join(f"{k} x{v}" for k, v in row["not_evaluated"].items())
                cells = [f"NOT EVALUATED ({reasons})"] + ["-" for _ in COLUMNS[1:]]
            else:
                cells = [fmt_rate(row["metrics"].get(key)) for key, _ in COLUMNS]
            lines.append(f"| {group} | {row['cohort']} | {row['stratum']} | {row['verification_status']} | "
                         f"{row['basis']} | {row['evaluated']}/{row['total']} | " + " | ".join(cells) + " |")
        lines += ["", f"Limitation: {LIMITATION}", ""]
    lines += ["## Strata without evaluated cases", ""]
    for item in report["not_evaluated"]:
        reasons = ", ".join(f"{k} x{v}" for k, v in item["reasons"].items())
        lines.append(f"- {item['stratum']}: NOT EVALUATED ({reasons})")
    if not report["not_evaluated"]:
        lines.append("- none")
    cov = report["coverage"]
    lines += ["", "## Coverage", "", f"- cases {cov['total']}, evaluated {cov['evaluated']}, NOT_IN_RELEASE "
              f"{cov['not_in_release']}, NOT_EVALUATED {json.dumps(cov['not_evaluated'], sort_keys=True)}"]
    for name, counts in cov["by_stratum"].items():
        lines.append(f"- {name}: {json.dumps(counts, sort_keys=True)}")
    lines += ["", "## Completeness and provenance (release level, no gold)", ""]
    for key, comp in report["completeness"].items():
        prov, fb = report["provenance"][key], report["forms_fallback"][key]
        silent = comp["silent_empty_pages"] if comp["silent_empty_pages"] is not None else "NOT EVALUATED"
        lines += [f"- `{key}`: page_count_gap {comp['page_count_gap']}, held_back {comp['held_back']}, empty pages "
                  f"{comp['empty_pages']}, silent empty pages {silent} (basis: {comp['explanation_basis']}), silent page "
                  f"drop rate {fmt_rate(comp['silent_page_drop_rate']) if comp['silent_page_drop_rate']['value'] is not None else 'NOT EVALUATED'}",
                  f"- `{key}`: gold record drops: {comp['gold_record_drops']['rows']} rows in "
                  f"{comp['gold_record_drops']['cases']} cases, {comp['gold_record_drops']['silent_cases']} cases without a "
                  f"review flag; caveat part {comp['gold_record_drops']['caveat_part']}",
                  f"- `{key}`: chunk page valid {fmt_rate(prov['chunk_page_valid'])}; boxes inside the page "
                  f"{fmt_rate(prov['bbox_in_bounds'])} ({prov['frame']})",
                  f"- `{key}`: forms {fb['forms']}, unverified {fb['unverified']}, fallback ok (generic + review) "
                  f"{fmt_rate(fb['fallback_ok'])}"]
    lines += ["", "## Uncertainty routing", ""]
    for key, unc in report["uncertainty"].items():
        lines += [f"- `{key}` (e3): OCR-origin chunks with quality=review {fmt_rate(unc['e3_ocr_origin_review'])}; "
                  f"'records not printed' chunks with review {fmt_rate(unc['e3_truncated_review'])}",
                  f"- `{key}` (e2): pages with status != ok: {unc['e2_flagged_pages']}; review share on them "
                  f"{fmt_rate(unc['e2_review_on_flagged_pages']) if unc['e2_flagged_pages'] else 'vacuous (0 flagged pages)'}",
                  f"- `{key}` (e1): {json.dumps(unc['e1'], sort_keys=True)}"]
    lines += ["", "## Triage: quality=review against gold 'defective'", "",
              "| Cases | n | TP | FP | FN | TN | Precision | Recall |", "|---|---|---|---|---|---|---|---|"]
    for name in ("all", "human_verified", "silver_reference"):
        t = report["triage"][name]
        label = t.get("label", "all counted evaluated cases (mixed references)")
        if name == "human_verified" and t["n"] == 0:
            lines.append(f"| human_verified | 0 | - | - | - | - | {NO_HUMAN} | - |")
            continue
        lines.append(f"| {name} ({label}) | {t['n']} | {t['TP']} | {t['FP']} | {t['FN']} | {t['TN']} | "
                     f"{fmt_rate(t['precision'])} | {fmt_rate(t['recall'])} |")
    lines += ["", "## Judge calibration", "", "| Judge | Rows | n | Abstained | Precision | Recall | p_o | kappa |",
              "|---|---|---|---|---|---|---|---|"]
    for row in report["judges"]:
        if row.get("status") != "computed":
            lines.append(f"| {row['judge']} | {row.get('label', '-')} | - | - | {row.get('status')} "
                         f"{row.get('reason') or ''} | - | - | - |")
            continue
        res, kappa = row["result"], row["result"]["kappa"]
        k_text = f"{kappa['kappa']:.4f}" if kappa["kappa"] is not None else kappa["reason"]
        p_o = f"{kappa['p_o']:.4f}" if kappa["p_o"] is not None else "-"
        lines.append(f"| {row['judge']} | {row['label']} | {kappa['n']} | {kappa['abstained']} | "
                     f"{fmt_rate(res['precision'])} | {fmt_rate(res['recall'])} | {p_o} | {k_text} |")
    lines += ["", "## Linked evaluations (not aggregated)", ""]
    for item in report["linked_evaluations"]:
        lines.append(f"- {item['name']}: `{item['command']}` (basis {item['reference_source']}; not aggregated)")
    lines += ["", f"## Reader changes (k1_reader_changed): {len(report['k1_reader_changed'])}", ""]
    for item in report["k1_reader_changed"]:
        lines.append(f"- {item['case_id']}: actual {item['actual_reader']}, basis {item['manifest_reference_source']} -> "
                     f"{item['reference_source']}")
    numeric = report["non_exact_numeric"]
    lines += ["", f"## Non-exact numeric outcomes (first {len(numeric['first'])} of {numeric['total']})", ""]
    for item in numeric["first"]:
        where = f"r{item['row']} c{item['col']}" if "row" in item else f"{item.get('row_key')} / {item.get('column')}"
        lines.append(f"- {item['case_id']} {where}: gold {item['gold']!r} pred {item['pred']!r} -> {item['outcome']}")
    if report["gates"] is not None:
        lines += ["", "## Gates", "", "| Gate | Metric | Threshold | Blocking | Value | Status |", "|---|---|---|---|---|---|"]
        for gate in report["gates"]:
            lines.append(f"| {gate['id']} | {gate['metric']} | {gate['comparator']} {gate['threshold']} | "
                         f"{gate['blocking']} | {gate['value']} | {gate['status']} |")
    return "\n".join(lines) + "\n"
