"""Provenance caveats sidecar (``provenance_caveats.jsonl``, design 7.1 with addendum R3-12 / R3-13 / B-1).

A caveat tells a consumer that the provenance of a K1 chunk, table or form is weaker than it looks: the source report
says it did not print some records, the page was (partly) read by OCR without a reference, the chunk was routed to
``quality: review``, a table was stitched across pages (and a continuation part carries the header of an earlier
page), a join was uncertain, or the source page is rotated. Every caveat comes from a signal the pipeline already
recorded in the release, or from the source PDF (``/Rotate`` and the upright turn of the text layer). There is no
caveat without its signal, and a record without a row has no known signal; that never means "verified".

The rules live in ``configs/corpus/provenance_caveats.json``. :func:`caveats_for_release` is pure over the release
content and an optional ``pdf_signals`` mapping; :func:`sidecar_emitter` builds ``pdf_signals`` through
``ctx.source_pdf`` (sha256-checked against ``files.jsonl``) and states in ``inputs`` what was evaluated.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Iterable, Mapping

REPO = Path(__file__).resolve().parents[3]
DEFAULT_RULES = REPO / "configs/corpus/provenance_caveats.json"
RULES_SCHEMA_VERSION = "provenance-caveat-rules/1"
ROW_SCHEMA_VERSION = "k1-provenance-caveats/1"
TAGS = ("truncated_source_print", "ocr_unverified", "quality_review", "multipage_stitch", "header_carried",
        "join_uncertain", "rotated_source", "unclaimed_source_grid")
RECORD_TYPES = ("table", "form", "chunk")  # release order of design 1.2 (files, pages, parents carry no caveat rows)
RULE_KEYS = {"schema_version", "description", "codes", "annotations", "ocr", "quality", "tables", "rotation"}


# ---------------------------------------------------------------------------------------------------- rules


def load_rules(path: Path | str | None = None) -> dict:
    """Read and check the rules file; any problem raises ``ValueError`` naming the key."""
    path = Path(path) if path is not None else DEFAULT_RULES
    rules = json.loads(path.read_text(encoding="utf-8"))
    return validate_rules(rules)


def validate_rules(rules: Any) -> dict:
    if not isinstance(rules, dict) or set(rules) - RULE_KEYS or not (RULE_KEYS - {"description"}) <= set(rules):
        raise ValueError(f"provenance caveat rules need the keys {sorted(RULE_KEYS - {'description'})}")
    if rules["schema_version"] != RULES_SCHEMA_VERSION:
        raise ValueError(f"provenance caveat rules: schema_version must be {RULES_SCHEMA_VERSION!r}")
    if set(rules["codes"]) != set(TAGS) or not all(isinstance(v, str) and v for v in rules["codes"].values()):
        raise ValueError(f"provenance caveat rules: codes must name exactly the tags {list(TAGS)}")
    notes = rules["annotations"]
    if not isinstance(notes.get("manifest_pointer"), list) or not all(isinstance(k, str) for k in notes["manifest_pointer"]):
        raise ValueError("provenance caveat rules: annotations.manifest_pointer must be a list of keys")
    if not isinstance(notes.get("fallback_config"), (str, type(None))):
        raise ValueError("provenance caveat rules: annotations.fallback_config must be a path or null")
    for key in ("note_table_max_gap_pt", "note_table_slack_pt"):
        if not isinstance(notes.get(key), (int, float)) or notes[key] < 0:
            raise ValueError(f"provenance caveat rules: annotations.{key} must be a number >= 0")
    if not isinstance(rules["ocr"].get("page_modes"), list) or not isinstance(rules["ocr"].get("text_layer_source_ref_prefix"), str):
        raise ValueError("provenance caveat rules: ocr.page_modes (list) and ocr.text_layer_source_ref_prefix (str) needed")
    if not isinstance(rules["quality"].get("review_values"), list):
        raise ValueError("provenance caveat rules: quality.review_values must be a list")
    if not all(isinstance(rules["tables"].get(k), str) for k in ("joined_status", "uncertain_status")):
        raise ValueError("provenance caveat rules: tables.joined_status and tables.uncertain_status needed")
    if (type(rules["tables"].get("detect_unclaimed_grids", False)) is not bool
            or not isinstance(rules["tables"].get("unclaimed_min_overlap", 0.9), (int, float))
            or not 0 < rules["tables"].get("unclaimed_min_overlap", 0.9) <= 1):
        raise ValueError("provenance caveat rules: invalid source grid detection settings")
    rotation = rules["rotation"]
    if not set(rotation.get("angles", [])) <= {90, 180, 270} or not rotation.get("angles"):
        raise ValueError("provenance caveat rules: rotation.angles must be a non-empty subset of 90/180/270")
    if not isinstance(rotation.get("table_finding_min_overlap"), (int, float)) or not 0 < rotation["table_finding_min_overlap"] <= 1:
        raise ValueError("provenance caveat rules: rotation.table_finding_min_overlap must be in (0, 1]")
    if not isinstance(rotation.get("transform_function"), str):
        raise ValueError("provenance caveat rules: rotation.transform_function must be a string")
    return rules


def annotation_patterns(manifest: Mapping, rules: Mapping) -> tuple[list[tuple[str, re.Pattern]], str]:
    """Patterns from the release's own K1 config (``annotation_kinds``), else from the QA annotations config."""
    value: Any = manifest
    for key in rules["annotations"]["manifest_pointer"]:
        value = value.get(key) if isinstance(value, Mapping) else None
    if isinstance(value, list) and value:
        return [(item["kind"], re.compile(item["pattern"], re.IGNORECASE)) for item in value], "release_manifest"
    fallback = rules["annotations"].get("fallback_config")
    if fallback:
        path = (REPO / fallback).resolve()
        if path.is_file():
            config = json.loads(path.read_text(encoding="utf-8"))
            return ([(item["name"], re.compile(item["regex"], re.IGNORECASE)) for item in config.get("patterns", [])],
                    Path(fallback).as_posix())
    return [], "none"


# ---------------------------------------------------------------------------------------------------- helpers


def _release(release: Path | str | Mapping) -> Mapping:
    if isinstance(release, Mapping):
        return release
    from .sidecars import load_release
    return load_release(Path(release))


def _record_pages(record: Mapping) -> list[int]:
    pages = set(record.get("pages") or [])
    pages.update(region["page"] for region in record.get("regions") or [] if region.get("page") is not None)
    pages.update(part["page"] for part in record.get("parts") or [] if part.get("page") is not None)
    if record.get("page") is not None:
        pages.add(record["page"])
    return sorted(pages)


def _overlap_over_smaller(a: list, b: list) -> float:
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0.0
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return (width * height) / smaller if smaller > 0 else 0.0


def _count(match: re.Match) -> int | None:
    groups = match.groupdict()
    raw = groups.get("n") if groups.get("n") is not None else (match.group(1) if match.re.groups else None)
    try:
        return int(str(raw).replace(",", "")) if raw is not None else None
    except ValueError:
        return None


def _key(caveat: Mapping) -> tuple[str, str]:
    return caveat["tag"], json.dumps(caveat["evidence"], sort_keys=True, ensure_ascii=False) + caveat["scope"]


class _Caveats:
    """Collects caveats per record, keyed by (record_type, record_id); deduplicates identical caveats."""

    def __init__(self, rules: Mapping):
        self.codes = rules["codes"]
        self.items: dict[tuple[str, str], dict[tuple, dict]] = {}

    def add(self, record_type: str, record_id: str, tag: str, evidence: dict, scope: str = "record") -> None:
        caveat = {"tag": tag, "code": self.codes[tag], "scope": scope, "evidence": evidence}
        self.items.setdefault((record_type, record_id), {})[_key(caveat)] = caveat

    def get(self, record_type: str, record_id: str) -> list[dict]:
        found = self.items.get((record_type, record_id), {})
        return [found[key] for key in sorted(found)]


# ---------------------------------------------------------------------------------------------------- core


def caveats_for_release(release: Path | str | Mapping, rules: Mapping,
                        pdf_signals: Mapping[tuple[str, int], Mapping] | None = None) -> list[dict]:
    """Caveat rows for every table, form and chunk with at least one signal, in release order.

    ``pdf_signals`` maps ``(file_id, page)`` to ``{"pdf_rotate": int, "upright_turn": int | None}``; pages missing
    from it were not evaluated and get no PDF-derived caveat.
    """
    return _rows(_release(release), rules, pdf_signals or {})[0]


def _rows(data: Mapping, rules: Mapping, pdf_signals: Mapping) -> tuple[list[dict], dict]:
    manifest = data["manifest"]
    pages = {(row["file_id"], row["page"]): row for row in data["pages"]}
    tables = {row["table_id"]: row for row in data["tables"]}
    forms = {row["form_id"]: row for row in data["forms"]}
    chunks_of_table: dict[str, list[dict]] = {}
    chunks_of_form: dict[str, list[dict]] = {}
    for chunk in data["chunks"]:
        if chunk.get("table_id"):
            chunks_of_table.setdefault(chunk["table_id"], []).append(chunk)
        if chunk.get("form_id"):
            chunks_of_form.setdefault(chunk["form_id"], []).append(chunk)
    found = _Caveats(rules)
    notes = _truncation(data, rules, found)
    _ocr(data, rules, found, pages, tables, forms)
    _quality(data, rules, found, chunks_of_table, chunks_of_form)
    _joins(data, rules, found, chunks_of_table)
    rotation = _rotation(data, rules, found, pages, chunks_of_table, chunks_of_form, pdf_signals)
    _unclaimed_grids(data, rules, found, pdf_signals)

    identity = manifest.get("identity")
    rows = []
    for record_type, group, id_key in (("table", "tables", "table_id"), ("form", "forms", "form_id"),
                                       ("chunk", "chunks", "chunk_id")):
        for record in data[group]:
            caveats = found.get(record_type, record[id_key])
            if not caveats:
                continue
            rows.append({"schema_version": ROW_SCHEMA_VERSION, "release_identity": identity,
                         "record_type": record_type, "record_id": record[id_key], "file_id": record["file_id"],
                         "page": record["page"] if record_type == "form" else None,
                         "chunk_id": record["chunk_id"] if record_type == "chunk" else None,
                         "table_id": record.get("table_id") if record_type in ("chunk", "table") else None,
                         "form_id": record.get("form_id") if record_type in ("chunk", "form") else None,
                         "caveats": caveats})
    return rows, {"annotations": notes, "rotation": rotation}


def _truncation(data: Mapping, rules: Mapping, found: _Caveats) -> dict:
    """``truncated_source_print``: a chunk line that IS an annotation of the report (anchored per line)."""
    patterns, source = annotation_patterns(data["manifest"], rules)
    gap, slack = rules["annotations"]["note_table_max_gap_pt"], rules["annotations"]["note_table_slack_pt"]
    regions_by_page: dict[tuple[str, int], list[tuple[str, list]]] = {}
    for table in data["tables"]:
        for region in table.get("regions") or []:
            regions_by_page.setdefault((table["file_id"], region["page"]), []).append((table["table_id"], region["bbox"]))
    matched = 0
    for chunk in data["chunks"]:
        lines = [line.strip() for line in (chunk.get("text") or "").splitlines() if line.strip()]
        for index, line in enumerate(lines):
            hit = next(((kind, m) for kind, pattern in patterns if (m := pattern.fullmatch(line))), None)
            if hit is None:
                continue
            matched += 1
            kind, match = hit
            regions = chunk.get("regions") or []
            page = regions[0]["page"] if len(regions) == 1 else chunk.get("page")
            evidence = {"text": line, "kind": kind, "count": _count(match), "page": page, "match": "none",
                        "match_reason": None, "table_id": None, "gap_pt": None}
            if len(regions) != 1:
                evidence["match_reason"] = "note_region_ambiguous"
            elif index != len(lines) - 1:
                evidence["match_reason"] = "note_not_last_line"  # the region bottom is not the note's bottom
            else:
                bottom = regions[0]["bbox"][3]
                below = sorted((round(bbox[1] - bottom, 2), table_id)
                               for table_id, bbox in regions_by_page.get((chunk["file_id"], page), [])
                               if -slack <= bbox[1] - bottom <= gap)
                if not below:
                    evidence["match_reason"] = "no_table_below_within_gap"
                elif len(below) > 1 and below[0][0] == below[1][0]:
                    evidence["match_reason"] = "tie"
                else:
                    evidence.update(match="geometric_below_same_page", table_id=below[0][1], gap_pt=below[0][0])
            found.add("chunk", chunk["chunk_id"], "truncated_source_print", evidence)
            if evidence["table_id"]:
                table_evidence = {k: v for k, v in evidence.items() if k != "table_id"}
                table_evidence["note_chunk_id"] = chunk["chunk_id"]
                found.add("table", evidence["table_id"], "truncated_source_print", table_evidence)
    return {"patterns_from": source, "lines_matched": matched}


def _text_layer_part(part: Mapping, rules: Mapping) -> bool:
    return str(part.get("source_ref") or "").startswith(rules["ocr"]["text_layer_source_ref_prefix"])


def _ocr(data: Mapping, rules: Mapping, found: _Caveats, pages: Mapping, tables: Mapping, forms: Mapping) -> None:
    """``ocr_unverified``: rule of ``qa.builtin_checks.check_ocr_flags``, minus text-layer records (R3-13)."""
    modes = set(rules["ocr"]["page_modes"])

    def flagged(file_id: str, page: int) -> str | None:
        row = pages.get((file_id, page))
        return row["mode"] if row is not None and row.get("mode") in modes else None

    def table_text_layer_on(table: Mapping, page: int) -> bool:
        parts = [part for part in table.get("parts") or [] if part.get("page") == page]
        return bool(parts) and all(_text_layer_part(part, rules) for part in parts)

    for table in data["tables"]:
        parts = table.get("parts") or []
        hit = []
        for page in _record_pages(table):
            mode = flagged(table["file_id"], page)
            if mode and not table_text_layer_on(table, page):
                hit.append((page, mode))
        if not hit:
            continue
        covered = {page for page, _ in hit}
        partial = (any(_text_layer_part(part, rules) for part in parts)
                   or any(part.get("page") not in covered for part in parts))
        for page, mode in hit:
            found.add("table", table["table_id"], "ocr_unverified", {"page": page, "mode": mode, "chunk_ocr": None},
                      "partial" if partial else "record")
    for form in data["forms"]:
        mode = flagged(form["file_id"], form["page"])
        if mode and not form.get("text_layer_only"):
            found.add("form", form["form_id"], "ocr_unverified", {"page": form["page"], "mode": mode, "chunk_ocr": None})
    for chunk in data["chunks"]:
        chunk_ocr = chunk.get("ocr") is True
        form = forms.get(chunk.get("form_id")) if chunk.get("form_id") else None
        table = tables.get(chunk.get("table_id")) if chunk.get("table_id") else None
        for page in _record_pages(chunk):
            row = pages.get((chunk["file_id"], page))
            mode = row.get("mode") if row is not None else None
            if not chunk_ocr:
                if mode not in modes:
                    continue
                if form is not None and form.get("text_layer_only"):
                    continue
                if table is not None and table_text_layer_on(table, page):
                    continue
            found.add("chunk", chunk["chunk_id"], "ocr_unverified", {"page": page, "mode": mode, "chunk_ocr": chunk_ocr})


def _quality(data: Mapping, rules: Mapping, found: _Caveats, chunks_of_table: Mapping, chunks_of_form: Mapping) -> None:
    """``quality_review``: the chunk; its table/form, ``partial`` unless every chunk of it is in review."""
    review = set(rules["quality"]["review_values"])
    for chunk in data["chunks"]:
        if chunk.get("quality") in review:
            found.add("chunk", chunk["chunk_id"], "quality_review",
                      {"quality": chunk["quality"], "review_chunks": None, "chunks": None})
    for record_type, members in (("table", chunks_of_table), ("form", chunks_of_form)):
        for record_id, chunks in members.items():
            flagged = [c for c in chunks if c.get("quality") in review]
            if flagged:
                found.add(record_type, record_id, "quality_review",
                          {"quality": sorted({c["quality"] for c in flagged})[0], "review_chunks": len(flagged),
                           "chunks": len(chunks)}, "record" if len(flagged) == len(chunks) else "partial")


def _joins(data: Mapping, rules: Mapping, found: _Caveats, chunks_of_table: Mapping) -> None:
    """``multipage_stitch``, ``header_carried`` (rule of ``qa.table_headers.continuation_headers``), ``join_uncertain``."""
    joined, uncertain = rules["tables"]["joined_status"], rules["tables"]["uncertain_status"]
    for table in data["tables"]:
        join = table.get("join") or {}
        status = join.get("status")
        members = chunks_of_table.get(table["table_id"], [])
        reasons = sorted(join.get("reasons") or [])
        if status == joined:
            parts = table.get("parts") or []
            part_pages = [part["page"] for part in parts]
            evidence = {"page_span": [min(part_pages), max(part_pages)] if part_pages else None,
                        "parts": [{"page": p["page"], "row_start": p.get("row_start"), "row_end": p.get("row_end")}
                                  for p in parts],
                        "join_reasons": reasons}
            found.add("table", table["table_id"], "multipage_stitch", evidence)
            for chunk in members:
                found.add("chunk", chunk["chunk_id"], "multipage_stitch", evidence)
            if table.get("header_rows") and parts:
                origin = parts[0]["page"]
                for part in parts[1:]:
                    if part.get("header"):
                        continue
                    for chunk in members:
                        if part["page"] in _record_pages(chunk):
                            found.add("chunk", chunk["chunk_id"], "header_carried",
                                      {"header_from_page": origin, "part_page": part["page"]})
        elif status == uncertain:
            evidence = {"join_reasons": reasons}
            found.add("table", table["table_id"], "join_uncertain", evidence)
            for chunk in members:
                found.add("chunk", chunk["chunk_id"], "join_uncertain", evidence)


def _rotation(data: Mapping, rules: Mapping, found: _Caveats, pages: Mapping, chunks_of_table: Mapping,
              chunks_of_form: Mapping, pdf_signals: Mapping) -> dict:
    """``rotated_source`` per (record, page) from (a) page normalisation, (b) form rotation, (c) a rotated table
    rule finding matched by page + bbox, (d) the PDF's upright turn (only when it is not 0 or unknown, R3-12)."""
    angles = set(rules["rotation"]["angles"])
    origins: dict[tuple[str, str, int], set[str]] = {}
    record_rotation: dict[tuple[str, str, int], Any] = {}

    def mark(record_type: str, record_id: str, page: int, origin: str, value: Any = None) -> None:
        origins.setdefault((record_type, record_id, page), set()).add(origin)
        if value is not None:
            record_rotation[(record_type, record_id, page)] = value

    page_origins: dict[tuple[str, int], set[str]] = {}
    for (file_id, page), row in pages.items():
        if row.get("rotation_attempts"):
            page_origins.setdefault((file_id, page), set()).add("page_normalized")
        signal = pdf_signals.get((file_id, page))
        if signal is not None and signal.get("upright_turn") not in (0, None):
            page_origins.setdefault((file_id, page), set()).add("pdf")
    for record_type, group, id_key in (("table", "tables", "table_id"), ("form", "forms", "form_id"),
                                       ("chunk", "chunks", "chunk_id")):
        for record in data[group]:
            for page in _record_pages(record):
                for origin in page_origins.get((record["file_id"], page), ()):
                    mark(record_type, record[id_key], page, origin)
    for form in data["forms"]:
        if form.get("rotation") in angles:
            mark("form", form["form_id"], form["page"], "form", form["rotation"])
            for chunk in chunks_of_form.get(form["form_id"], []):
                mark("chunk", chunk["chunk_id"], form["page"], "form", form["rotation"])
    findings = data["manifest"].get("table_findings") or {}
    unmatched = 0
    minimum = rules["rotation"]["table_finding_min_overlap"]
    for file_id in sorted(findings):
        for item in findings[file_id] or []:
            rotation = item.get("rotation") if isinstance(item, Mapping) else None
            if not (isinstance(rotation, list) and len(rotation) == 2 and rotation[1] in angles and item.get("bbox")):
                continue
            scored = sorted(((_overlap_over_smaller(region["bbox"], item["bbox"]), table["table_id"])
                             for table in data["tables"] if table["file_id"] == file_id
                             for region in table.get("regions") or [] if region.get("page") == item.get("page")),
                            reverse=True)
            scored = [s for s in scored if s[0] >= minimum]
            if not scored or (len(scored) > 1 and scored[0][0] == scored[1][0] and scored[0][1] != scored[1][1]):
                unmatched += 1
                continue
            table_id = scored[0][1]
            mark("table", table_id, item["page"], "table_rule", list(rotation))
            for chunk in chunks_of_table.get(table_id, []):
                if item["page"] in _record_pages(chunk):
                    mark("chunk", chunk["chunk_id"], item["page"], "table_rule", list(rotation))
    file_of = {}
    for record_type, group, id_key in (("table", "tables", "table_id"), ("form", "forms", "form_id"),
                                       ("chunk", "chunks", "chunk_id")):
        for record in data[group]:
            file_of[(record_type, record[id_key])] = record["file_id"]
    for (record_type, record_id, page), sources in origins.items():
        file_id = file_of[(record_type, record_id)]
        signal = pdf_signals.get((file_id, page)) or {}
        turn = signal.get("upright_turn")
        row = pages.get((file_id, page)) or {}
        to_upright = None
        if turn not in (0, None):
            to_upright = {"function": rules["rotation"]["transform_function"], "angle": turn,
                          "displayed_width": row.get("width"), "displayed_height": row.get("height")}
        evidence = {"page": page, "origins": sorted(sources), "pdf_rotate": signal.get("pdf_rotate"),
                    "upright_turn": turn, "frame": "displayed", "to_upright": to_upright,
                    "record_rotation": record_rotation.get((record_type, record_id, page))}
        found.add(record_type, record_id, "rotated_source", evidence)
    return {"table_findings_unmatched": unmatched}


def counts(rows: Iterable[Mapping]) -> dict:
    by_tag: dict[str, dict[str, int]] = {}
    total = 0
    for row in rows:
        for tag in sorted({c["tag"] for c in row["caveats"]}):
            by_tag.setdefault(tag, {}).setdefault(row["record_type"], 0)
            by_tag[tag][row["record_type"]] += 1
        total += len(row["caveats"])
    return {"records_by_tag": {tag: dict(sorted(v.items())) for tag, v in sorted(by_tag.items())}, "caveats": total}


# ---------------------------------------------------------------------------------------------------- PDF signals


def source_grids_on_page(layer: dict, page: int) -> list[dict]:
    """Report proved source panels independently of the published tables."""
    from .activity_detail import RULE as ACTIVITY_RULE, TITLE, upright_panel
    from .financial_grids import FINANCIAL, RULE as FINANCIAL_RULE, financial_panels
    from .ruled_panels import key
    from .text_layer import physical_box

    text = layer["text"]
    panels = []
    if TITLE in key(text) and (grid := upright_panel(layer, page)):
        panels.append({"page": page, "bbox": physical_box(grid.bbox, layer), "rows": len(grid.rows),
                       "columns": len(grid.header), "expected_parts": grid.sequence[1], "rule": ACTIVITY_RULE})
    if FINANCIAL.search(text):
        for item in financial_panels(layer):
            panels.append({"page": page, "bbox": item["bbox"], "rows": len(item["grid"]) - 1,
                           "columns": len(item["grid"][0]), "expected_parts": 1, "rule": FINANCIAL_RULE})
    return panels


def _unclaimed_grids(data: Mapping, rules: Mapping, found: _Caveats, signals: Mapping) -> None:
    if not rules["tables"].get("detect_unclaimed_grids"):
        return
    minimum = rules["tables"].get("unclaimed_min_overlap", 0.9)
    tables_on, chunks_on = {}, {}
    for table in data["tables"]:
        for part in table.get("parts") or ():
            tables_on.setdefault((table["file_id"], part["page"]), []).append((table, part))
    for chunk in data["chunks"]:
        for page in _record_pages(chunk):
            chunks_on.setdefault((chunk["file_id"], page), []).append(chunk)
    for address, signal in signals.items():
        for panel in signal.get("grid_candidates", ()):
            if any(table["num_cols"] == panel["columns"] and len(table["pages"]) >= panel["expected_parts"]
                   and table["num_rows"] - table["header_rows"] >= panel["rows"]
                   and _overlap_over_smaller(part["bbox"], panel["bbox"]) >= minimum
                   for table, part in tables_on.get(address, ())):
                continue
            choices = chunks_on.get(address, ())
            if not choices:
                continue
            def affinity(chunk):
                overlap = max((_overlap_over_smaller(region["bbox"], panel["bbox"]) for region in chunk.get("regions", ())
                               if region["page"] == panel["page"]), default=0)
                return overlap, chunk["chunk_id"]
            chunk = max(choices, key=affinity)
            found.add("chunk", chunk["chunk_id"], "unclaimed_source_grid", panel, "partial")


def pdf_signals_for_release(data: Mapping, source_pdf, rules: Mapping) -> tuple[dict, dict]:
    """``{(file_id, page): {"pdf_rotate", "upright_turn"}}`` for every page of every file whose source PDF passes the
    sha256 check, plus ``{file_id: "evaluated" | reason}``. OCR-only pages get ``upright_turn: None`` (no text layer
    is read for them)."""
    from .text_layer import open_pdfium, source_document_cache, source_page

    signals: dict[tuple[str, int], dict] = {}
    status: dict[str, str] = {}
    page_rows: dict[str, list[dict]] = {}
    for row in data["pages"]:
        page_rows.setdefault(row["file_id"], []).append(row)
    for file_row in data["files"]:
        file_id = file_row["file_id"]
        path, reason = source_pdf(file_id)
        if path is None:
            status[file_id] = reason
            continue
        collected = {}
        try:
            with source_document_cache(Path(path)):
                with open_pdfium(Path(path)) as pdf:
                    rotations = {row["page"]: pdf[row["page"] - 1].get_rotation() for row in page_rows.get(file_id, [])}
                for row in page_rows.get(file_id, []):
                    turn = None
                    grids = []
                    if row.get("mode") != "ocr":
                        layer = source_page(Path(path), row["page"], upright=True)
                        turn = layer["upright_turn"]
                        if rules["tables"].get("detect_unclaimed_grids"):
                            grids = source_grids_on_page(layer, row["page"])
                    collected[(file_id, row["page"])] = {"pdf_rotate": rotations[row["page"]], "upright_turn": turn}
                    if grids:
                        collected[(file_id, row["page"])]["grid_candidates"] = grids
        except Exception as error:  # noqa: BLE001 - a reader failure is recorded, the file gets no PDF-derived caveat
            status[file_id] = f"not_evaluated: reader_error {file_id}: {type(error).__name__}"
            continue
        signals.update(collected)
        status[file_id] = "evaluated"
    return signals, status


def sidecar_emitter(ctx: Any) -> Any:
    """Emitter for ``provenance_caveats.jsonl`` (registered in ``configs/corpus/sidecar_emitters/``)."""
    from .sidecars import EmitterOutput

    rules = load_rules(ctx.config_path if ctx.config_path is not None else DEFAULT_RULES)
    signals, status = pdf_signals_for_release(ctx.release, ctx.source_pdf, rules)
    rows, extra = _rows(ctx.release, rules, signals)
    failed = sorted({reason.split(": ", 1)[1] if reason.startswith("not_evaluated: ") else reason
                     for reason in status.values() if reason != "evaluated"})
    inputs = {"pdf_signals": "evaluated" if status and not failed else
              ("not_evaluated: " + "; ".join(failed) if failed else "not_evaluated: no files"),
              "pdf_signals_files": dict(sorted(status.items())),
              "annotation_patterns": extra["annotations"]["patterns_from"]}
    result = counts(rows)
    result.update(annotation_lines_matched=extra["annotations"]["lines_matched"],
                  table_findings_unmatched=extra["rotation"]["table_findings_unmatched"])
    return EmitterOutput(rows=rows, counts=result, inputs=inputs)
