"""Build the frozen Track A gold manifest (configs/benchmarks/track_a_gold_v1.json) from its curation spec.

    python scripts/build_track_a_gold.py build --spec configs/benchmarks/track_a_gold_v1.spec.json \
        --out configs/benchmarks/track_a_gold_v1.json [--raw data/raw] [--check]

The builder reads only the sources the spec cites (tracked gold files, annotation records, log entries, preserved
benchmark manifests by pointer + digest) and, with ``--raw``, the source PDFs through the pypdfium2 text layer. It never
reads K1 output. ``--check`` rebuilds in memory and exits 1 on any difference with ``--out``. Without ``--raw`` the
PDF-derived fields (page rotations, text-layer verification, ``local_pdf``) are taken from the existing manifest and
only their structure is checked. Exit codes: 0 ok, 1 build/curation failure or drift (message names the case or file).

Imports: standard library, ``jsonschema`` and ``graph_builder.corpus.text_layer`` (pypdfium2) only (design addendum
R3-7: no import of the K1 extraction modules, so gold cannot be copied from pipeline output by construction).
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata
from typing import Any

REPO = Path(__file__).resolve().parents[1]
VISUAL_READERS = ("human_render", "render_transcription", "render_inspection")
STRATA_ORDER = ("native_table", "multipage_table", "rotated_table", "rimbase_form", "ocr_scan", "cost_sensitive",
                "page_text")
# The review receipt is applied through spec overrides. Cross-track experiments use their own reference data.
NON_REFERENCE_FILES = frozenset({"data/gold/ingestion/human_gold_decisions_v1.json",
                                 "configs/benchmarks/track_a_rbac_queries_v1.json",
                                 "configs/benchmarks/track_a_cross_track_summary_v1.json"})


def is_other_track_benchmark(relative: str) -> bool:
    """Files under configs/benchmarks/track_<X>_* owned by sibling tracks (B, C, ...) are outside Track A's registry."""
    return relative.startswith("configs/benchmarks/track_") and not relative.startswith("configs/benchmarks/track_a_")


class BuildError(Exception):
    """A curation or build failure; the message names the case or file."""


# ------------------------------------------------------------------------------------------------------ helpers
DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"), "-")


def norm_text(value: Any) -> str:
    """Same rule as ``eval_metrics.norm_text`` (kept local: the builder imports no evaluator module)."""
    text = unicodedata.normalize("NFC", "" if value is None else str(value)).translate(DASHES)
    text = "".join(" " if ch.isspace() or unicodedata.category(ch) == "Zs" else ch for ch in text)
    return " ".join(text.split())


def norm_loose(value: Any) -> str:
    """Same rule as ``eval_metrics.norm_loose``."""
    text = norm_text(value).casefold()
    if text.endswith(":"):
        text = text[:-1].rstrip()
    return re.sub(r"\s+([,.;:])", r"\1", text)


def derive_reference_source(reference_reader: str, k1_reader: str) -> str:
    """Reader rule of design 2.2 with addendum R3-11 (same rule as ``eval_gold.derive_reference_source``)."""
    if reference_reader in VISUAL_READERS:
        return reference_reader
    if reference_reader == "undocumented":
        return "undocumented"
    if reference_reader == "ocr" or k1_reader == "ocr":
        return "independent_reader"
    if reference_reader == "pdfium" and k1_reader in ("pdfium_text_layer", "mixed"):
        return "same_text_layer"
    return "independent_text_layer"


def rel(path: Path) -> str:
    return path.resolve().relative_to(REPO).as_posix()


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise BuildError(f"{rel(path) if path.is_absolute() else path}: cannot read JSON: {error}") from error


def sha256_lf(path: Path) -> str:
    """sha256 of the file with CRLF normalised to LF (checkout line endings must not change a digest)."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def sha256_bytes(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def read_csv(path: Path) -> list[list[str]]:
    text = path.read_text(encoding="utf-8-sig")
    return [list(row) for row in csv.reader(io.StringIO(text))]


def pointer_get(document: Any, pointer: str) -> Any:
    value = document
    for part in pointer.split("/")[1:]:
        part = part.replace("~1", "/").replace("~0", "~")
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def select(items: Any, filter_: dict | None) -> Any:
    if not filter_ or not isinstance(items, list):
        return items
    return [item for item in items if all(item.get(k) == v for k, v in filter_.items())]


def slug(text: str, limit: int = 40) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return value[:limit].strip("-") or "x"


# -------------------------------------------------------------------------------------------- text-layer bands
def _center(box: list[float]) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _inside(box: list[float], region: list[float], tol: float) -> bool:
    cx, cy = _center(box)
    return region[0] - tol <= cx <= region[2] + tol and region[1] - tol <= cy <= region[3] + tol


def _ordered(words: list[dict]) -> list[dict]:
    return sorted(words, key=lambda w: (w.get("row", 0), w["bbox"][0], w["bbox"][1]))


def find_sequences(words: list[dict], value: str) -> list[list[dict]]:
    """Every contiguous word sequence (reading order) whose texts join, without spaces, to ``value`` without spaces."""
    target = "".join(norm_text(value).split())
    if not target:
        return []
    ordered, found = _ordered(words), []
    for start in range(len(ordered)):
        joined = ""
        for end in range(start, len(ordered)):
            joined += "".join(norm_text(ordered[end]["text"]).split())
            if joined == target:
                found.append(ordered[start:end + 1])
                break
            if not target.startswith(joined):
                break
    return found


def _union(words: list[dict]) -> list[float]:
    return [min(w["bbox"][0] for w in words), min(w["bbox"][1] for w in words),
            max(w["bbox"][2] for w in words), max(w["bbox"][3] for w in words)]


def _boxes(words: list[dict]) -> list[list[float]]:
    return [[round(v, 2) for v in w["bbox"]] for w in words]


def _column_bounds(boxes: list[list[float]], clip: list[float], tol: float, case_id: str) -> list[float]:
    for left, right in zip(boxes, boxes[1:]):
        if not left[0] < right[0]:
            raise BuildError(f"{case_id}: printed header labels are not left to right")
    bounds = [clip[0] - tol]
    bounds += [(left[2] + right[0]) / 2 for left, right in zip(boxes, boxes[1:])]
    return bounds + [clip[2] + tol]


def _row_bounds(anchors: list[list[float]], top: float, clip: list[float], tol: float) -> list[tuple[float, float]]:
    bands = []
    for index, box in enumerate(anchors):
        upper = top if index == 0 else (anchors[index - 1][3] + box[1]) / 2
        lower = clip[3] + tol if index == len(anchors) - 1 else (box[3] + anchors[index + 1][1]) / 2
        bands.append((upper, lower))
    return bands


def _header_columns(inside: list[dict], header: list[list[str]], width: int, case_id: str,
                    matched: list[dict]) -> tuple[list[list[float]], float]:
    column_boxes = []
    bottom = None
    for j in range(width):
        words = []
        for r, row in enumerate(header):
            cell = row[j] if j < len(row) else ""
            if not norm_text(cell):
                continue
            found = find_sequences(inside, cell)
            if not found:
                raise BuildError(f"{case_id}: header {cell!r} (row {r}, column {j}) not found inside clip_upright")
            words += found[0]
            matched.append({"value_index": [r, j], "word_boxes": _boxes(found[0])})
        if not words:
            raise BuildError(f"{case_id}: column {j} has no printed header label; bands cannot be formed")
        column_boxes.append(_union(words))
        bottom = max(bottom or 0.0, column_boxes[-1][3])
    return column_boxes, bottom or 0.0


def _in_band(words: list[dict], x: tuple[float, float], y: tuple[float, float]) -> list[dict]:
    return [w for w in words if x[0] <= _center(w["bbox"])[0] <= x[1] and y[0] <= _center(w["bbox"])[1] <= y[1]]


def verify_grid(layer: dict, clip: list[float], grid: list[list[str]], header_rows: int, tol: float,
                case_id: str) -> list[dict]:
    """Every header cell, row anchor and body cell must occur as a contiguous word sequence inside ``clip`` in the row
    band of its row and the column band of its column; empty body cells must have no word in their band.
    Column bands: boundaries halfway between neighbouring printed header labels. Row bands: halfway between the anchors
    (first non-empty cell) of neighbouring rows. Returns the matched word boxes per value."""
    if header_rows < 1:
        raise BuildError(f"{case_id}: a text-layer grid needs at least one printed header row")
    width = max(len(row) for row in grid)
    inside = [w for w in layer["words"] if _inside(w["bbox"], clip, tol)]
    matched: list[dict] = []
    column_boxes, header_bottom = _header_columns(inside, grid[:header_rows], width, case_id, matched)
    cols = _column_bounds(column_boxes, clip, tol, case_id)
    anchors, anchored_rows, last_bottom = [], [], header_bottom
    for i in range(header_rows, len(grid)):
        row = grid[i]
        first = next((j for j, cell in enumerate(row) if norm_text(cell)), None)
        if first is None:
            continue
        candidates = [seq for seq in find_sequences(_in_band(inside, (cols[first], cols[first + 1]),
                                                             (last_bottom, clip[3] + tol)), row[first])
                      if min(_center(w["bbox"])[1] for w in seq) > last_bottom]
        if not candidates:
            raise BuildError(f"{case_id}: row {i} anchor {row[first]!r} not found below the previous row in column "
                             f"{first}")
        box = _union(min(candidates, key=lambda seq: _union(seq)[1]))
        anchors.append(box)
        anchored_rows.append(i)
        last_bottom = box[3]
    for (upper, lower), i in zip(_row_bounds(anchors, header_bottom, clip, tol), anchored_rows):
        for j in range(width):
            value = grid[i][j] if j < len(grid[i]) else ""
            region = _in_band(inside, (cols[j], cols[j + 1]), (upper, lower))
            if not norm_text(value):
                if region:
                    raise BuildError(f"{case_id}: cell (row {i}, column {j}) is empty in the spec but the text layer "
                                     f"prints {' '.join(w['text'] for w in _ordered(region))!r} in its band")
                continue
            found = find_sequences(region, value)
            if not found:
                raise BuildError(f"{case_id}: value {value!r} (row {i}, column {j}) not found in its row/column band")
            matched.append({"value_index": [i, j], "word_boxes": _boxes(found[0])})
    return matched


def verify_keyed(layer: dict, clip: list[float], header_labels: list[str], row_keys: list[str], cells: list[dict],
                 tol: float, case_id: str) -> list[dict]:
    """Keyed cells: column bands from ``header_labels`` (every printed header, left to right), row bands from the
    ``row_keys`` found top to bottom; every cell value must lie in its (row, column) band."""
    inside = [w for w in layer["words"] if _inside(w["bbox"], clip, tol)]
    matched: list[dict] = []
    column_boxes, header_bottom = _header_columns(inside, [header_labels], len(header_labels), case_id, [])
    cols = _column_bounds(column_boxes, clip, tol, case_id)
    anchors, last_bottom = [], header_bottom
    for key in row_keys:
        candidates = [seq for seq in find_sequences(inside, key) if min(_center(w["bbox"])[1] for w in seq) > last_bottom]
        if not candidates:
            raise BuildError(f"{case_id}: row key {key!r} not found below the previous row")
        anchors.append(_union(min(candidates, key=lambda seq: _union(seq)[1])))
        last_bottom = anchors[-1][3]
    bands = dict(zip(row_keys, _row_bounds(anchors, header_bottom, clip, tol)))
    for index, cell in enumerate(cells):
        if cell["row_key"] not in bands:
            raise BuildError(f"{case_id}: cell {index} row key {cell['row_key']!r} is not listed in row_keys")
        if cell["column"] not in header_labels:
            raise BuildError(f"{case_id}: cell {index} column {cell['column']!r} is not listed in header_labels")
        j = header_labels.index(cell["column"])
        region = _in_band(inside, (cols[j], cols[j + 1]), bands[cell["row_key"]])
        if not norm_text(cell["value"]):
            if region:
                raise BuildError(f"{case_id}: cell {index} is empty in the spec but its band holds text")
            continue
        found = find_sequences(region, cell["value"])
        if not found:
            raise BuildError(f"{case_id}: value {cell['value']!r} (row {cell['row_key']!r}, column {cell['column']!r}) "
                             f"not found in its row/column band")
        matched.append({"value_index": index, "word_boxes": _boxes(found[0])})
    return matched


def verify_right(layer: dict, clip: list[float], key: str, value: str, tol: float, case_id: str) -> list[dict]:
    """A label-value pair printed on one row: the value is the word sequence that starts at the first word right of
    the label, in the label's row band."""
    inside = [w for w in layer["words"] if _inside(w["bbox"], clip, tol)]
    labels = find_sequences(inside, key)
    if not labels:
        raise BuildError(f"{case_id}: label {key!r} not found inside clip_upright")
    label = _union(labels[0])
    right = sorted((w for w in inside if w["bbox"][0] >= label[2] - tol
                    and label[1] - tol <= _center(w["bbox"])[1] <= label[3] + tol), key=lambda w: w["bbox"][0])
    target = "".join(norm_text(value).split())
    joined, used = "", []
    for word in right:
        joined += "".join(norm_text(word["text"]).split())
        used.append(word)
        if joined == target:
            return used
        if not target.startswith(joined):
            break
    raise BuildError(f"{case_id}: value {value!r} not found right of label {key!r} in its row band")


def mask_match(value: str, masks: list[str]) -> bool:
    return bool(norm_text(value)) and any(re.search(pattern, norm_text(value)) for pattern in masks)


def text_layer_case(entry: dict, pdf: Path, eval_cfg: dict, reader_version: str, pdf_sha: str) -> tuple[dict, dict, list]:
    """Verify one curated text-layer spec entry; returns (ground_truth, extraction, bbox)."""
    from graph_builder.corpus import text_layer

    case_id, tol, masks = entry["case_id"], float(eval_cfg["band_tolerance_pt"]), eval_cfg["mask_values"]
    layer = text_layer.source_page(pdf, entry["page"], upright=True)
    clip = entry["clip_upright"]
    if entry["kind"] == "table_grid":
        matched = verify_grid(layer, clip, entry["grid"], entry["header_rows"], tol, case_id)
        grid = entry["grid"]
        truth = {"header_rows": entry["header_rows"], "num_rows": len(grid), "num_cols": max(len(r) for r in grid),
                 "grid": grid}
    elif entry["kind"] == "keyed_cells":
        for cell in entry["cells"]:
            if cell.get("masked") and not mask_match(cell["value"], masks):
                raise BuildError(f"{case_id}: masked value {cell['value']!r} is not a printed mask")
        matched = verify_keyed(layer, clip, entry["header_labels"], entry["row_keys"], entry["cells"], tol, case_id)
        truth = {"cells": [{k: c[k] for k in ("row_key", "column", "value", "masked") if k in c} for c in entry["cells"]]}
    elif entry["kind"] == "form_kv":
        grids = {}
        for name, block in sorted(entry.get("verify_grids", {}).items()):
            grids[name] = (block["grid"], verify_grid(layer, block["clip_upright"], block["grid"], block["header_rows"],
                                                      tol, f"{case_id}/{name}"))
        matched = []
        for index, pair in enumerate(entry["pairs"]):
            if pair.get("masked") and not mask_match(pair["value"], masks):
                raise BuildError(f"{case_id}: masked value {pair['value']!r} of {pair['key']!r} is not a printed mask")
            how = pair["verify"]
            if how.get("direction") == "right":
                words = verify_right(layer, clip, pair["key"], pair["value"], tol, case_id)
                matched.append({"value_index": index, "word_boxes": _boxes(words)})
            elif "grid" in how:
                grid, grid_matches = grids[how["grid"]]
                if grid[how["row"]][how["col"]] != pair["value"]:
                    raise BuildError(f"{case_id}: pair {index} value {pair['value']!r} differs from verify grid "
                                     f"{how['grid']} cell ({how['row']}, {how['col']})")
                hit = [m for m in grid_matches if m["value_index"] == [how["row"], how["col"]]]
                header = [m for m in grid_matches if m["value_index"] == [0, how["col"]]]
                if not hit or not header:
                    raise BuildError(f"{case_id}: pair {index} has no verified grid position")
                matched.append({"value_index": index, "word_boxes": hit[0]["word_boxes"],
                                "key_word_boxes": header[0]["word_boxes"]})
            else:
                raise BuildError(f"{case_id}: pair {index} has no verify rule")
        truth = {"pairs": [{k: p[k] for k in ("block", "key", "value", "masked") if k in p} for p in entry["pairs"]],
                 "complete": False, "blanks_listed": False}
    else:
        raise BuildError(f"{case_id}: text-layer kind {entry['kind']!r} is not supported")
    extraction = {"reader": "pypdfium2", "reader_version": reader_version, "page": entry["page"],
                  "clip_upright": clip, "upright_turn": int(layer.get("upright_turn") or 0), "pdf_sha256": pdf_sha,
                  "matched": matched}
    bbox = [round(v, 2) for v in text_layer.physical_box(list(clip), layer)]
    return truth, extraction, bbox


def check_verifier_doc(label: str, verified_by: str, documented_in: str) -> None:
    doc = (REPO / documented_in).resolve()
    try:
        doc.relative_to(REPO.resolve())
        text = doc.read_text(encoding="utf-8", errors="replace")
        clean = verified_by.strip()
        named = bool(clean) and re.search(rf"(?<!\w){re.escape(clean)}(?!\w)", text) is not None
    except (ValueError, OSError):
        named = False
    if not named:  # R3-6 point 3: the repo file must name the verifier as a distinct name
        raise BuildError(f"{label}: documented_in {documented_in!r} does not name verified_by {verified_by!r}")


# ----------------------------------------------------------------------------------------------------- builder
class Builder:
    def __init__(self, spec_path: Path, raw: Path | None, existing: dict | None):
        self.spec_path = spec_path
        self.spec = read_json(spec_path)
        self.raw = raw
        self.existing = existing or {}
        self.existing_cases = {c["case_id"]: c for c in self.existing.get("cases", [])}
        self.eval_cfg = read_json(REPO / self.spec["eval_config"])
        self.cases: list[dict] = []
        self.duplicates: list[dict] = []
        self.sources: dict[str, dict] = {}
        self.notes: list[str] = []
        self._rotations: dict[tuple[str, int], int | None] = {}
        self._raw_index: dict[str, Path] | None = None
        self._external_doc_ids: dict[str, str] = {}

    # -------- sources and PDFs
    def raw_index(self) -> dict[str, Path]:
        if self._raw_index is None:
            self._raw_index = {}
            if self.raw is not None:
                for path in sorted(self.raw.rglob("*.pdf")):
                    self._raw_index.setdefault(sha256_bytes(path), path)
        return self._raw_index

    def local_sources(self) -> None:
        for key, src in self.spec["sources"].items():
            entry = {k: src[k] for k in ("original_name", "sha256", "url", "licence", "redistributable",
                                         "in_demo_release", "purposes") if k in src}
            for optional in ("family", "note", "number_locale"):
                if optional in src:
                    entry[optional] = src[optional]
            if self.raw is not None:
                path = self.raw / src["original_name"]
                if path.is_file():
                    actual = sha256_bytes(path)
                    if actual != src["sha256"]:
                        raise BuildError(f"{rel(path)}: sha256 {actual} differs from spec source {key}")
                    entry["local_pdf"] = path.resolve().relative_to(REPO).as_posix()
                else:
                    entry["local_pdf"] = None
            else:
                entry["local_pdf"] = (self.existing.get("sources", {}).get(key) or {}).get("local_pdf")
            self.sources[key] = entry

    def pdf_path(self, source_key: str) -> Path | None:
        local = self.sources[source_key].get("local_pdf")
        return REPO / local if local and self.raw is not None else None

    def page_rotation(self, source_key: str, page: int, case_id: str) -> int | None:
        if self.raw is None:
            previous = self.existing_cases.get(case_id)
            return previous.get("page_rotation") if previous else None
        pdf = self.pdf_path(source_key)
        if pdf is None:
            return None
        if (source_key, page) not in self._rotations:
            import pypdfium2 as pdfium

            document = pdfium.PdfDocument(str(pdf))
            try:
                self._rotations[(source_key, page)] = int(document[page - 1].get_rotation())
            finally:
                document.close()
        return self._rotations[(source_key, page)]

    # -------- case assembly
    def cls(self, name: str) -> dict:
        base = dict(self.spec["annotation_classes"][name])
        for override in self.spec.get("verification_overrides", []):
            if override["source_class"] == name:  # flip path of R3-6 point 5: one spec line per source class
                check_verifier_doc(f"verification_overrides {name}", override["verified_by"],
                                   override["documented_in"])
                base.update({"annotation_basis": "named_human_verification", "verified_by": override["verified_by"],
                             "documented_in": override["documented_in"], "reference_reader": "human_render"})
        return base

    def case_override(self, case_id: str) -> dict | None:
        for override in self.spec.get("case_verification_overrides", []):
            if override["case_id"] == case_id:
                check_verifier_doc(f"case_verification_overrides {case_id}", override["verified_by"],
                                   override["documented_in"])
                return override
        return None

    def add_case(self, *, case_id: str, source_key: str, pages: list[int], stratum: str, kind: str, class_name: str,
                 k1_reader: str, caveat: str, source: dict, ground_truth: dict | None = None,
                 ground_truth_ref: dict | None = None, tags: list[str] | None = None, bbox: list | None = None,
                 region: str | None = None, extra: dict | None = None, reference_reader: str | None = None) -> dict:
        if source_key not in self.sources:
            raise BuildError(f"{case_id}: unknown source_key {source_key!r}")
        klass = self.cls(class_name)
        per_case = self.case_override(case_id)
        if per_case is not None:
            klass = dict(klass, annotation_basis="named_human_verification", verified_by=per_case["verified_by"],
                         documented_in=per_case["documented_in"], reference_reader="human_render")
            reader = "human_render"
            if per_case.get("note"):
                caveat = f"{caveat} | human_review: {per_case['note']}"
        else:
            reader = reference_reader or klass["reference_reader"]
        verified = klass["annotation_basis"] == "named_human_verification"
        case: dict[str, Any] = {
            "case_id": case_id, "doc_id": source_key,
            "source_key": source_key, "page_numbers": pages,
            "page_rotation": self.page_rotation(source_key, pages[0], case_id), "stratum": stratum, "kind": kind,
            "tags": sorted(set(tags or [])),
            "verification_status": "human_verified" if verified else "silver_reference",
            "annotation_basis": klass["annotation_basis"], "reference_reader": reader, "k1_reader_expected": k1_reader,
            "reference_source": derive_reference_source(reader, k1_reader), "verification_caveat": caveat,
            "source": dict(source)}
        case["doc_id"] = self.doc_ids.get(source_key, source_key)
        if verified:
            case["source"]["verified_by"] = klass["verified_by"]
            case["source"]["documented_in"] = klass["documented_in"]
        elif klass.get("documented_in") and "documented_in" not in case["source"]:
            case["source"]["documented_in"] = klass["documented_in"]
        rotation = case["page_rotation"]
        if rotation:
            case["tags"] = sorted(set(case["tags"]) | {f"rotated_{rotation}"})
        if self.sources[source_key].get("local_pdf") or self.sources[source_key]["in_demo_release"]:
            if self.spec.get("design_set_all_local", True):
                case["tags"] = sorted(set(case["tags"]) | {"design_set"})
        if region:
            case["region"] = region
        if bbox is not None:
            case["bbox"] = [round(float(v), 2) for v in bbox]
        if ground_truth is not None:
            case["ground_truth"] = ground_truth
        if ground_truth_ref is not None:
            case["ground_truth_ref"] = ground_truth_ref
        if extra:
            case.update(extra)
        self.cases.append(case)
        return case

    @property
    def doc_ids(self) -> dict[str, str]:
        return {key: src.get("doc_id", key) for key, src in self.spec["sources"].items()} | self._external_doc_ids

    def data_gold(self) -> None:
        block = self.spec["data_gold"]
        tables = {t["id"]: t for t in read_json(REPO / block["tables_file"])}
        for item in block["tables"]:
            record = tables.get(item["entry"])
            if record is None:
                raise BuildError(f"{block['tables_file']}: entry {item['entry']!r} not found")
            csv_path = REPO / record["csv"]
            rows = read_csv(csv_path)
            caveat = f"{record['annotator']} | reviewed: {record['reviewed']}"
            source = {"file": block["tables_file"], "entry": record["id"], "csv": record["csv"],
                      "csv_sha256": sha256_lf(csv_path)}
            if record["format"] == "grid":
                truth = {"header_rows": record["header_rows"], "num_rows": len(rows),
                         "num_cols": max(len(r) for r in rows), "grid": rows}
                self.add_case(case_id=item["case_id"], source_key=item["source_key"], pages=[record["page"]],
                              stratum=item["stratum"], kind="table_grid", class_name="data_gold",
                              k1_reader=item["k1_reader_expected"], caveat=caveat, source=source, ground_truth=truth,
                              tags=item.get("tags"), bbox=record["bbox"])
            elif record["format"] == "form_fields":
                header, body = rows[0], rows[1:]
                if [h.strip().lower() for h in header] != ["block", "field", "value"]:
                    raise BuildError(f"{record['csv']}: form_fields CSV header must be block,field,value")
                pairs = [{"block": r[0], "key": r[1], "value": r[2]} for r in body]
                self.form_duplicate(item, record, pairs, caveat, source)
            else:
                raise BuildError(f"{block['tables_file']}: entry {record['id']} has unknown format {record['format']!r}")
        allowed = set(self.eval_cfg["phrase_item_types"])
        for item in block["pages"]:
            path = REPO / item["file"]
            record = read_json(path)
            by_id = {i["id"]: i for i in record["items"]}
            phrases, excluded = [], []
            for item_id in record["reading_order"]:
                entry = by_id[item_id]
                if entry["type"] in allowed:
                    phrases.append(entry["text"])
                else:
                    reason = {"table": "table_item_not_phrase", "checkbox_selected": "checkbox_state_not_scored",
                              "checkbox_unselected": "checkbox_state_not_scored"}.get(entry["type"],
                                                                                      "item_type_not_scored_v1")
                    excluded.append({"item_id": item_id, "type": entry["type"], "reason": reason})
            listed = set(record["reading_order"])
            for entry in record["items"]:
                if entry["id"] not in listed:
                    excluded.append({"item_id": entry["id"], "type": entry["type"], "reason": "not_in_reading_order"})
            print(f"page gold {item['file']}: {len(phrases)} phrases, {len(excluded)} excluded items", file=sys.stderr)
            self.add_case(case_id=item["case_id"], source_key=item["source_key"], pages=[record["page"]],
                          stratum="page_text", kind="page_phrases", class_name="data_gold",
                          k1_reader=item["k1_reader_expected"],
                          caveat=f"{record['annotator']} | reviewed: {record['reviewed']}",
                          source={"file": item["file"], "entry": f"{record['doc_id']} p{record['page']}"},
                          ground_truth={"phrases": [{"page": record["page"], "phrases": phrases}]},
                          tags=item.get("tags"), extra={"excluded_items": excluded})

    def form_duplicate(self, item: dict, record: dict, pairs: list[dict], caveat: str, source: dict) -> None:
        """Duplicate rule (design 2.3, F2): a data/gold form_fields record is a second case only when one of its pairs is
        not contained in the counted case of the same page."""
        target = next((c for c in self.cases if c["case_id"] == item["duplicate_of"]), None)
        if target is None:
            raise BuildError(f"{item['case_id']}: duplicate_of {item['duplicate_of']!r} must be built first")
        counted = {(norm_loose(p["key"]), norm_loose(p["value"])) for p in target["ground_truth"]["pairs"]}
        missing = [p for p in pairs if (norm_loose(p["key"]), norm_loose(p["value"])) not in counted]
        entry = {"entry": record["id"], "file": source["file"], "duplicate_of": item["duplicate_of"],
                 "pairs": len(pairs), "pairs_not_contained": len(missing)}
        if not missing:
            entry["decision"] = "contained_no_case_written"
            self.duplicates.append(entry)
            return
        entry["decision"] = "second_case_written_excluded_from_aggregates"
        self.duplicates.append(entry)
        self.add_case(case_id=item["case_id"], source_key=item["source_key"], pages=[record["page"]],
                      stratum=item["stratum"], kind="form_kv", class_name="data_gold",
                      k1_reader=item["k1_reader_expected"], caveat=caveat, source=source,
                      ground_truth={"pairs": pairs, "complete": False, "blanks_listed": False},
                      tags=(item.get("tags") or []) + [f"duplicate_page_of:{item['duplicate_of']}"])

    def annotation_csv(self, manifest_path: str, csv_ref: str) -> Path:
        mapping = read_json(REPO / self.spec["annotation_paths"])["paths"]
        if csv_ref not in mapping:
            raise BuildError(f"{manifest_path}: csv {csv_ref!r} has no entry in {self.spec['annotation_paths']}")
        return REPO / self.spec["annotation_root"] / mapping[csv_ref]

    def annotations(self) -> None:
        for item in self.spec["annotation_records"]:
            records = {r["id"]: r for r in read_json(REPO / item["manifest"])}
            record = records.get(item["entry"])
            if record is None:
                raise BuildError(f"{item['manifest']}: entry {item['entry']!r} not found")
            if record.get("status") != "corrected":
                raise BuildError(f"{item['manifest']}: entry {item['entry']} is not status corrected")
            if record.get("source_sha256") != self.spec["sources"][item["source_key"]]["sha256"]:
                raise BuildError(f"{item['case_id']}: record source_sha256 differs from spec source {item['source_key']}")
            csv_path = self.annotation_csv(item["manifest"], record["csv"])
            rows = read_csv(csv_path)
            caveat = " | ".join(s for s in (record.get("annotator"), record.get("review")) if s)
            source = {"file": item["manifest"], "entry": record["id"], "csv": rel(csv_path),
                      "csv_sha256": sha256_lf(csv_path)}
            if item["kind"] == "form_kv":
                header, body = rows[0], rows[1:]
                if [h.strip().lower() for h in header] != ["block", "key", "value"]:
                    raise BuildError(f"{rel(csv_path)}: form CSV header must be block,key,value")
                pairs = [{"block": r[0], "key": r[1], "value": r[2]} for r in body]
                listed = [(p["block"], p["key"], p["value"]) for p in record["pairs"]]
                if listed != [(p["block"], p["key"], p["value"]) for p in pairs]:
                    raise BuildError(f"{item['case_id']}: CSV pairs differ from the manifest pairs of {record['id']}")
                truth = {"pairs": pairs, "complete": False, "blanks_listed": True}
                self.add_case(case_id=item["case_id"], source_key=item["source_key"], pages=[record["page"]],
                              stratum=item["stratum"], kind="form_kv", class_name="annotation_set",
                              k1_reader=item["k1_reader_expected"], caveat=caveat, source=source, ground_truth=truth,
                              tags=item.get("tags"))
            elif item["kind"] == "table_grid":
                truth = {"header_rows": record["header_rows"], "num_rows": len(rows),
                         "num_cols": max(len(r) for r in rows), "grid": rows}
                self.add_case(case_id=item["case_id"], source_key=item["source_key"], pages=list(record["pages"]),
                              stratum=item["stratum"], kind="table_grid", class_name="annotation_set",
                              k1_reader=item["k1_reader_expected"], caveat=caveat, source=source, ground_truth=truth,
                              tags=item.get("tags"), bbox=record["parts"][0]["bbox"])
            else:
                raise BuildError(f"{item['case_id']}: annotation kind {item['kind']!r} not supported")

    def scan_cells(self) -> None:
        for item in self.spec["scan_cells"]:
            data = read_json(REPO / item["file"])
            method = data["annotation"]["method"]
            for key, src in sorted(data["sources"].items()):
                source_key = f"{item['source_prefix']}-{slug(key, 30)}"
                self.add_external_source(source_key, key, src["file"], src["sha256"], src.get("url"),
                                         family=src.get("operator"))
            for case in data["cases"]:
                key_col = case["key_columns"][0]
                cells = []
                for row in case["rows"]:
                    for j, value in enumerate(row):
                        if j == key_col or value is None:
                            continue
                        cells.append({"row_key": row[key_col], "column": case["column_names"][j], "value": value})
                self.add_case(case_id=f"{item['case_prefix']}-{slug(case['id'], 50)}",
                              source_key=f"{item['source_prefix']}-{slug(case['source'], 30)}",
                              pages=[case["source_page"]], stratum="ocr_scan", kind="keyed_cells",
                              class_name="scan_transcription", k1_reader=item["k1_reader_expected"], caveat=method,
                              source={"file": item["file"], "entry": case["id"]}, region=case["id"],
                              ground_truth={"cells": cells, "key_column_index": key_col},
                              tags=[f"split:{data['sources'][case['source']].get('split', 'unknown')}"])

    def add_external_source(self, key: str, doc_id: str, name: str, sha: str, url: str | None,
                            family: str | None = None, purposes: list[str] | None = None) -> None:
        if key in self.sources:
            return
        local = self.raw_index().get(sha) if self.raw is not None else None
        entry = {"original_name": name, "sha256": sha, "url": url, "licence": None, "redistributable": False,
                 "in_demo_release": False, "purposes": purposes or ["gold"]}
        if family:
            entry["family"] = family
        if self.raw is not None:
            entry["local_pdf"] = rel(local) if local else None
        else:
            entry["local_pdf"] = (self.existing.get("sources", {}).get(key) or {}).get("local_pdf")
        self.sources[key] = entry
        self._external_doc_ids[key] = doc_id

    def log_joins(self) -> None:
        for block in self.spec["log_joins"]:
            log_path, _, anchor = block["log_entry"].partition("#")
            text = (REPO / log_path).read_text(encoding="utf-8")
            if norm_text(block["caveat_quote"]) not in norm_text(text):
                raise BuildError(f"{block['log_entry']}: quoted caveat not found verbatim in {log_path}")
            if f"**{anchor} " not in text:
                raise BuildError(f"{block['log_entry']}: entry {anchor} not found in {log_path}")
            for pair in block["pairs"]:
                self._join_case(block, pair, log_path, anchor)

    def _join_case(self, block: dict, pair: dict, log_path: str, anchor: str) -> None:
        pages = pair["pages"]
        source_key = pair.get("source_key", block["source_key"])
        prefix = pair.get("case_prefix", block["case_prefix"])
        self.add_case(case_id=f"{prefix}-p{'-'.join(map(str, pages))}", source_key=source_key, pages=pages,
                      stratum="multipage_table", kind="table_join", class_name=block["class"],
                      k1_reader=block["k1_reader_expected"], caveat=block["caveat_quote"],
                      source={"file": log_path, "entry": anchor, "log_entry": block["log_entry"]},
                      ground_truth={"pages": pages, "expected": pair["expected"]}, tags=block.get("tags"))

    def text_layer_cases(self) -> None:
        import importlib.metadata

        version = importlib.metadata.version("pypdfium2") if self.raw is not None else None
        klass = self.cls("curated_text_layer")
        for entry in self.spec["text_layer_cases"]:
            case_id = entry["case_id"]
            caveat = (f"curator-typed from {entry['curated_from']}; verified against the pypdfium2 upright text layer "
                      f"by build_track_a_gold.py (band tolerance {self.eval_cfg['band_tolerance_pt']} pt); "
                      f"{self.spec['curator_statement']}")
            if self.raw is not None:
                pdf = self.pdf_path(entry["source_key"])
                if pdf is None:
                    raise BuildError(f"{case_id}: source PDF {self.sources[entry['source_key']]['original_name']} "
                                     f"not found under --raw")
                truth, extraction, bbox = text_layer_case(entry, pdf, self.eval_cfg, version,
                                                          self.sources[entry["source_key"]]["sha256"])
            else:
                previous = self.existing_cases.get(case_id)
                if previous is None:
                    raise BuildError(f"{case_id}: text-layer case needs --raw (no existing manifest entry to check)")
                truth = copy.deepcopy(previous.get("ground_truth"))
                extraction = previous["source"].get("extraction")
                bbox = previous.get("bbox")
                expected = spec_truth(entry)
                if truth != expected:
                    raise BuildError(f"{case_id}: existing ground truth differs from the spec")
            source = {"file": rel(self.spec_path), "entry": case_id, "curated_from": entry["curated_from"],
                      "extraction": extraction}
            if self.raw is None and extraction is None:
                source.pop("extraction")
            self.add_case(case_id=case_id, source_key=entry["source_key"], pages=[entry["page"]],
                          stratum=entry["stratum"], kind=entry["kind"], class_name="curated_text_layer",
                          k1_reader=entry["k1_reader_expected"], caveat=caveat, source=source, ground_truth=truth,
                          tags=entry.get("tags"), bbox=bbox, extra={"notes": entry["notes"]} if entry.get("notes") else None,
                          reference_reader=klass["reference_reader"])

    def external_references(self) -> None:
        """Preserved benchmark manifests (git-ignored): pointer + canonical digest only, no values (licence gate)."""
        seen_phrase_pages: set[tuple[str, int]] = set()
        seen_cells: dict[tuple[str, int], tuple[str, set]] = {}
        for block in self.spec["external_references"]:
            path = REPO / block["file"]
            if not path.is_file():
                previous = [c for c in self.existing.get("cases", [])
                            if (c.get("ground_truth_ref") or {}).get("file") == block["file"]]
                for case in previous:
                    self.cases.append(copy.deepcopy(case))
                    key = case["source_key"]
                    if key not in self.sources and key in self.existing.get("sources", {}):
                        self.sources[key] = copy.deepcopy(self.existing["sources"][key])
                self.notes.append(f"{block['file']}: reference_file_absent; {len(previous)} cases kept from --out")
                continue
            data = read_json(path)
            caveat = " | ".join(norm_text(data[f]) for f in block["caveat_fields"] if data.get(f))
            for index, doc in enumerate(data["documents"]):
                source_key = f"x-{doc['sha256'][:12]}"
                self.add_external_source(source_key, doc["doc_id"], doc["file"], doc["sha256"], doc.get("source_url"),
                                         family=doc.get("family"))
                cohort = doc.get("cohort") or block["cohort_default"]
                tags = ["holdout", f"cohort:{cohort}"]
                for page in sorted(doc.get("critical_phrases", {}), key=int):
                    if (doc["sha256"], int(page)) in seen_phrase_pages:
                        continue
                    seen_phrase_pages.add((doc["sha256"], int(page)))
                    pointer = f"/documents/{index}/critical_phrases/{page}"
                    self.add_case(case_id=self.ext_id(block["short"], doc["doc_id"], int(page), "ph"),
                                  source_key=source_key, pages=[int(page)], stratum="page_text", kind="page_phrases",
                                  class_name="preserved", k1_reader=block["k1_reader_expected"],
                                  reference_reader=block["phrase_reader"],
                                  caveat=caveat, tags=tags,
                                  source={"file": block["file"], "entry": doc["doc_id"],
                                          "documented_in": f"{block['file']} fields {', '.join(block['caveat_fields'])}"},
                                  ground_truth_ref={"file": block["file"], "pointer": pointer,
                                                    "adapter": "preserved_phrases/1",
                                                    "sha256": canonical_sha256(pointer_get(data, pointer))})
                if not block.get("table_cells") or not doc.get("table_cells"):
                    continue
                cell_caveat = norm_text(data.get(block["table_caveat_field"], "")) or caveat
                for page in sorted({c["page"] for c in doc["table_cells"]}):
                    cells = select(doc["table_cells"], {"page": page})
                    keys = {(c["row"], c["column"]) for c in cells}
                    dedupe = []
                    prior = seen_cells.get((doc["sha256"], page))
                    if prior is not None:
                        if keys <= prior[1]:
                            self.duplicates.append({"file": block["file"], "entry": doc["doc_id"], "page": page,
                                                    "duplicate_of": prior[0], "decision": "contained_no_case_written"})
                            continue
                        dedupe = [prior[0]]
                    pointer = f"/documents/{index}/table_cells"
                    case_id = self.ext_id(block["short"], doc["doc_id"], page, "kc")
                    ref = {"file": block["file"], "pointer": pointer, "filter": {"page": page},
                           "adapter": "preserved_table_cells/1", "sha256": canonical_sha256(cells)}
                    if dedupe:
                        ref["dedupe_against"] = dedupe
                    self.add_case(case_id=case_id, source_key=source_key, pages=[page], stratum=block["cells_stratum"],
                                  kind="keyed_cells", class_name="preserved", k1_reader=block["k1_reader_expected"],
                                  reference_reader=block["cells_reader"], caveat=cell_caveat, tags=tags,
                                  source={"file": block["file"], "entry": doc["doc_id"],
                                          "documented_in": f"{block['file']} field {block['table_caveat_field']}"},
                                  ground_truth_ref=ref)
                    seen_cells[(doc["sha256"], page)] = (case_id, keys | (prior[1] if prior else set()))

    def validation_reference(self) -> None:
        block = self.spec["validation_reference"]
        path = REPO / block["file"]
        sources = {e["id"]: e for e in read_json(REPO / block["sources_file"])["entries"]}
        if not path.is_file():
            previous = [c for c in self.existing.get("cases", [])
                        if (c.get("ground_truth_ref") or {}).get("file") == block["file"]]
            for case in previous:
                self.cases.append(copy.deepcopy(case))
                if case["source_key"] in self.existing.get("sources", {}):
                    self.sources.setdefault(case["source_key"], copy.deepcopy(self.existing["sources"][case["source_key"]]))
            self.notes.append(f"{block['file']}: reference_file_absent; {len(previous)} cases kept from --out")
            return
        data = read_json(path)
        caveat = norm_text(data["method"])

        def rule(rules: list[dict], family: str, default: str) -> str:
            return next((r["value"] for r in rules if re.search(r["family_regex"], family)), default)

        def doc_tags(doc_id: str, family: str) -> list[str]:
            tags = ["holdout", f"cohort:{block['cohort']}"]
            if re.search(block["synthetic_family_regex"], family):
                tags.append("synthetic_source")
            if re.search(block["design_set_family_regex"], family):
                tags.append("design_set")
            return tags

        def source_key(doc_id: str, family: str) -> str:
            entry = sources.get(doc_id)
            if entry is None:
                raise BuildError(f"{block['file']}: document {doc_id!r} has no row in {block['sources_file']}")
            key = f"x-{entry['sha256'][:12]}"
            self.add_external_source(key, doc_id, Path(entry["source"]).name, entry["sha256"], entry["source"],
                                     family=family)
            return key

        pages: dict[tuple[str, int], str] = {}
        for probe in data["probes"]:
            pages.setdefault((probe["doc_id"], probe["page"]), probe["family"])
        for (doc_id, page), family in sorted(pages.items()):
            items = select(data["probes"], {"doc_id": doc_id, "page": page})
            self.add_case(case_id=self.ext_id("vr", doc_id, page, "ph"), source_key=source_key(doc_id, family),
                          pages=[page], stratum=rule(block["phrase_stratum_rules"], family, "page_text"),
                          kind="page_phrases", class_name="preserved",
                          k1_reader=rule(block["k1_reader_rules"], family, "docling"),
                          reference_reader=rule(block["phrase_reader_rules"], family, "poppler"), caveat=caveat,
                          tags=doc_tags(doc_id, family),
                          source={"file": block["file"], "entry": doc_id,
                                  "documented_in": f"{block['file']} field method"},
                          ground_truth_ref={"file": block["file"], "pointer": "/probes",
                                            "filter": {"doc_id": doc_id, "page": page},
                                            "adapter": "validation_reference/1", "sha256": canonical_sha256(items)},
                          extra={"notes": "adapter: field probes -> label + ' ' + value; phrase probes -> value; "
                                          "original_scorer_used_normalize_prose"})
        for index, table in enumerate(data["tables"]):
            family = table["family"]
            pointer = f"/tables/{index}"
            self.add_case(case_id=self.ext_id("vr", table["doc_id"], table["page"], slug(table["name"], 20)),
                          source_key=source_key(table["doc_id"], family), pages=[table["page"]],
                          stratum=rule(block["table_stratum_rules"], family, "native_table"), kind="keyed_cells",
                          region=table["name"], class_name="preserved",
                          k1_reader=rule(block["k1_reader_rules"], family, "docling"),
                          reference_reader=rule(block["table_reader_rules"], family, "poppler"), caveat=caveat,
                          tags=doc_tags(table["doc_id"], family),
                          source={"file": block["file"], "entry": f"{table['doc_id']}/{table['name']}",
                                  "documented_in": f"{block['file']} field method"},
                          ground_truth_ref={"file": block["file"], "pointer": pointer,
                                            "adapter": "validation_reference/1",
                                            "sha256": canonical_sha256(pointer_get(data, pointer))})

    def ext_id(self, short: str, doc_id: str, page: int, suffix: str) -> str:
        base = f"x-{short}-{slug(doc_id, 44)}-p{page}-{suffix}"
        if len(base) > 80:
            base = f"x-{short}-{hashlib.sha256(doc_id.encode()).hexdigest()[:10]}-p{page}-{suffix}"[:80]
        return base

    # -------- manifest-level blocks
    def registry(self) -> list[dict]:
        rows = {}
        for row in self.spec["source_registry"]:
            if row["file"] in rows:
                raise BuildError(f"source_registry: duplicate row {row['file']}")
            rows[row["file"]] = dict(row)
        own = set(self.spec["registry_own_files"]) | NON_REFERENCE_FILES
        covered: list[str] = []
        for folder, pattern, optional in [tuple(x) for x in self.spec["registry_folders"]]:
            base = REPO / folder
            if not base.is_dir():
                if optional:
                    continue
                raise BuildError(f"registry folder {folder} is missing")
            covered += [rel(p) for p in sorted(base.glob(pattern)) if p.is_file()]
        for file in covered:
            if file in own or is_other_track_benchmark(file):
                continue
            if file not in rows:
                raise BuildError(f"{file}: no source_registry row (every gold file needs a decision)")
        counts = {}
        for case in self.cases:
            for ref in {case["source"].get("file"), case["source"].get("csv"),
                        (case.get("ground_truth_ref") or {}).get("file")} - {None}:
                counts[ref] = counts.get(ref, 0) + 1
        result = []
        for file, row in sorted(rows.items()):
            row["case_count"] = counts.get(file, 0)
            row.setdefault("reasons", [])
            if row["decision"] != "inline_cases" and not row["reasons"]:
                raise BuildError(f"source_registry {file}: decision {row['decision']} needs reasons")
            result.append(row)
        return result

    def strata(self) -> dict:
        result = {}
        for name in STRATA_ORDER:
            spec = self.spec["strata"][name]
            counted = [c for c in self.cases if c["stratum"] == name
                       and not any(t.startswith("duplicate_page_of:") for t in c["tags"])]
            local = [c for c in counted if self.sources[c["source_key"]].get("in_demo_release")
                     or self.sources[c["source_key"]].get("local_pdf")]
            status = "EVALUATED" if local else "NOT EVALUATED"
            reason = None
            if not counted:
                reason = "no_cases: " + spec.get("reason_if_empty", "no tracked ground truth for this stratum")
            elif not local:
                reason = "no_case_source_pdf_local: every case is NOT_IN_RELEASE until its PDF is downloaded and released"
            result[name] = {"description": spec["description"], "status": status, "reason": reason,
                            "case_count": len(counted)}
        return result

    def build(self) -> dict:
        self.local_sources()
        self.annotations()
        self.data_gold()
        self.scan_cells()
        self.log_joins()
        self.text_layer_cases()
        self.external_references()
        self.validation_reference()
        ids = [c["case_id"] for c in self.cases]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise BuildError(f"duplicate case ids: {dupes}")
        cited = {c["source_key"] for c in self.cases}
        for key, src in self.sources.items():
            if "gold" in src["purposes"] and key not in cited:
                raise BuildError(f"source {key}: purpose gold but cited by no case")
            if src["purposes"] == ["rbac_holdout"] and key in cited:
                raise BuildError(f"source {key}: rbac_holdout-only source is cited by a case")
        human_count = sum(1 for c in self.cases if c["verification_status"] == "human_verified")
        verifier_search = dict(self.spec["named_verifier_search"], human_verified_cases=human_count)
        manifest = {
            "schema_version": "track_a_gold/1", "name": self.spec["name"], "frozen": self.spec["frozen"],
            "verification_policy": self.spec["verification_policy"], "owner_decisions": self.spec["owner_decisions"],
            "frames": self.spec["frames"],
            "spec": {"file": rel(self.spec_path), "sha256": sha256_lf(self.spec_path),
                     "eval_config": self.spec["eval_config"], "eval_config_sha256": sha256_lf(REPO / self.spec["eval_config"]),
                     "pdf_fields": "verified_from_raw" if self.raw is not None else "copied_from_existing_manifest"},
            "named_verifier_search": verifier_search,
            "sources": dict(sorted(self.sources.items())),
            "strata": self.strata(),
            "linked_evaluations": self.spec["linked_evaluations"],
            "source_registry": self.registry(),
            "duplicates": sorted(self.duplicates, key=lambda d: json.dumps(d, sort_keys=True)),
            "cases": sorted(self.cases, key=lambda c: c["case_id"]),
        }
        manifest["spec"].pop("pdf_fields")  # build mode is reported on stderr, not stored (check must not differ)
        return manifest


def spec_truth(entry: dict) -> dict:
    """The ground truth a curated text-layer spec entry produces (without the PDF check)."""
    if entry["kind"] == "table_grid":
        grid = entry["grid"]
        return {"header_rows": entry["header_rows"], "num_rows": len(grid), "num_cols": max(len(r) for r in grid),
                "grid": grid}
    if entry["kind"] == "keyed_cells":
        return {"cells": [{k: c[k] for k in ("row_key", "column", "value", "masked") if k in c} for c in entry["cells"]]}
    return {"pairs": [{k: p[k] for k in ("block", "key", "value", "masked") if k in p} for p in entry["pairs"]],
            "complete": False, "blanks_listed": False}


def validate_manifest(manifest: dict) -> None:
    import jsonschema

    schema = read_json(REPO / "configs/benchmarks/track_a_gold.schema.json")
    errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(manifest), key=lambda e: list(e.path))
    if errors:
        first = errors[0]
        raise BuildError(f"manifest schema error at {'/'.join(map(str, first.path))}: {first.message[:300]}")


def dumps(manifest: dict) -> str:
    return json.dumps(manifest, ensure_ascii=False, indent=1) + "\n"


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["build"])
    parser.add_argument("--spec", type=Path, default=REPO / "configs/benchmarks/track_a_gold_v1.spec.json")
    parser.add_argument("--out", type=Path, default=REPO / "configs/benchmarks/track_a_gold_v1.json")
    parser.add_argument("--raw", type=Path, default=None, help="folder of source PDFs (data/raw)")
    parser.add_argument("--check", action="store_true", help="rebuild in memory and compare with --out")
    args = parser.parse_args(argv)
    spec = args.spec if args.spec.is_absolute() else REPO / args.spec
    out = args.out if args.out.is_absolute() else REPO / args.out
    raw = None if args.raw is None else (args.raw if args.raw.is_absolute() else REPO / args.raw)
    try:
        existing = read_json(out) if out.is_file() else None
        if args.check and existing is None:
            raise BuildError(f"{rel(out)}: --check needs an existing manifest")
        builder = Builder(spec, raw, existing)
        manifest = builder.build()
        validate_manifest(manifest)
        for note in builder.notes:
            print(f"NOTE {note}", file=sys.stderr)
        mode = "pdf fields verified from --raw" if raw is not None else "pdf fields copied from existing manifest"
        text = dumps(manifest)
        if args.check:
            if existing != json.loads(text):
                old = {c["case_id"]: c for c in existing.get("cases", [])}
                new = {c["case_id"]: c for c in manifest["cases"]}
                differing = sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))
                other = sorted(k for k in set(existing) | set(manifest) if k != "cases" and existing.get(k) != manifest.get(k))
                print(f"ERROR drift: cases {differing[:20]} (total {len(differing)}); blocks {other}", file=sys.stderr)
                return 1
            print(f"check ok: {len(manifest['cases'])} cases ({mode})")
            return 0
        write_atomic(out, text)
        counts: dict[str, int] = {}
        for case in manifest["cases"]:
            counts[case["stratum"]] = counts.get(case["stratum"], 0) + 1
        print(json.dumps({"out": rel(out), "cases": len(manifest["cases"]), "by_stratum": dict(sorted(counts.items())),
                          "human_verified": sum(c["verification_status"] == "human_verified" for c in manifest["cases"]),
                          "mode": mode}, sort_keys=True))
        return 0
    except BuildError as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
