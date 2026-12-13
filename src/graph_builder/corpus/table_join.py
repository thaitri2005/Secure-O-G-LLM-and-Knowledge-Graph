"""Join a table that is cut by a page break into one logical K1 table (FR-25). Optional K1 option ``table_join``; absent = no joining.

Class of problems: a ruled or borderless table that ends the body of page p and goes on at the top of page p+1. Corpus processing keeps one
physical table per page (``join.status = single``); this module decides, per pair (last table of page p, first table of page p+1), from
geometry and content whether the second is the continuation of the first, and assembles one K1 table when the evidence is strong.

Decision, from page geometry of the source PDF (PDFium text layer, display orientation) and the table grids:

* ``separate``: a hard condition fails (unsupported source or rotation, no text layer, a table does not end / start the page body, other column
  count, other x extent, a numeric column that restarts, an already multi-page table). The tables stay as they are.
* ``uncertain``: the geometry matches but nothing shows that the second table continues the first. The tables stay separate and both carry
  ``join.status = uncertain`` with the reason; a join is never forced.
* ``joined``: the geometry matches and at least one continuation signal holds: the header rows of the first table repeat at the top of the
  second table (also found on the PDF text layer), or the first table holds nothing but header-like rows (an orphaned header).

Nothing here knows a document id, a page number or a text string; thresholds and the marker pattern come from the configuration. Failures
never lose data: a pair that cannot be examined is reported with a machine-readable reason and stays separate. The text of table chunks is
never changed (a repeated header stays in the chunk text of the part that prints it), so chunk offsets and digests do not move; only the
table record, the parent of the later part's chunks and its ``row_start`` / ``row_end`` change (see ``apply_groups`` and ``k1_build``).
"""
from __future__ import annotations

from collections import Counter
import copy
import re
from pathlib import Path
from typing import Any, Callable

OPTION_KEYS = {"sources", "rotations", "page", "running_text", "boundary", "structure", "continuity"}
SECTION_KEYS = {
    "page": {"header_band_frac", "footer_band_frac", "frame_slack_pt", "page_size_tolerance_pt"},
    "running_text": {"cell_pt", "min_pages_frac", "top_zone_frac", "bottom_zone_frac", "max_pages"},
    "boundary": {"bottom_gap_max_frac", "top_gap_max_frac", "word_slack_pt"},
    "structure": {"x_tolerance_rel", "min_region_words"},
    "continuity": {"header_x_tolerance_rel", "header_min_words", "series_min_rows"},
}
REASONS_SEPARATE = ("already_multipage", "empty_table", "source_not_supported", "rotation_unsupported", "rotation_differs", "page_size_differs",
                    "no_text_layer", "a_not_at_page_end", "b_not_at_page_start", "column_count_differs", "x_extent_differs",
                    "series_restarts", "header_cell_spans_body", "report_context_differs", "invariant_failed", "pdf_unreadable")


def validate_table_join(options: Any) -> dict[str, Any]:
    """Check the ``table_join`` option of the K1 configuration. No defaults: every key is required."""
    if not isinstance(options, dict) or set(options) != OPTION_KEYS:
        raise ValueError(f"table_join must contain exactly {sorted(OPTION_KEYS)}")
    sources = options["sources"]
    if not isinstance(sources, list) or not sources or any(item not in ("docling", "textlayer") for item in sources) or len(set(sources)) != len(sources):
        raise ValueError("table_join sources must be a non-empty list of distinct names from: docling, textlayer")
    rotations = options["rotations"]
    if not isinstance(rotations, list) or not rotations or any(type(item) is not int or item not in (0, 90, 180, 270) for item in rotations):
        raise ValueError("table_join rotations must be a non-empty list of page rotations (0, 90, 180, 270)")
    for name, keys in SECTION_KEYS.items():
        section = options[name]
        optional = {"split_activity_rows", "require_source_proof", "merge_split_rows"} if name == "continuity" else set()
        if not isinstance(section, dict) or set(section) - optional != keys:
            raise ValueError(f"table_join {name} must contain exactly {sorted(keys)}")
        for flag in optional:
            if type(section.get(flag, False)) is not bool:
                raise ValueError(f"table_join {name}.{flag} must be a boolean")
    numeric = {"page": ("header_band_frac", "footer_band_frac", "frame_slack_pt", "page_size_tolerance_pt"),
               "running_text": ("cell_pt", "min_pages_frac", "top_zone_frac", "bottom_zone_frac"),
               "boundary": ("bottom_gap_max_frac", "top_gap_max_frac", "word_slack_pt"), "structure": ("x_tolerance_rel",),
               "continuity": ("header_x_tolerance_rel",)}
    for name, keys in numeric.items():
        for key in keys:
            value = options[name][key]
            if type(value) not in (int, float) or value < 0:
                raise ValueError(f"table_join {name} {key} must be a non-negative number")
    for name, key in (("running_text", "max_pages"), ("structure", "min_region_words"), ("continuity", "header_min_words"),
                      ("continuity", "series_min_rows")):
        if type(options[name][key]) is not int or options[name][key] < 1:
            raise ValueError(f"table_join {name} {key} must be a positive integer")
    for key in ("min_pages_frac", "top_zone_frac", "bottom_zone_frac"):
        if not 0 < options["running_text"][key] <= 1:
            raise ValueError(f"table_join running_text {key} must be above 0 and at most 1")
    return options


# ---------------------------------------------------------------- geometry helpers (pure; words are {"text", "bbox": [l, t, r, b], "row"})

def norm_text(text: Any) -> str:
    return " ".join(str(text or "").lower().replace("_", " ").split())


def norm_row(row: list[Any]) -> tuple[str, ...]:
    return tuple(norm_text(cell) for cell in row)


def words_inside(box: list[float], words: list[dict], slack: float) -> list[dict]:
    return [w for w in words if w["bbox"][0] >= box[0] - slack and w["bbox"][2] <= box[2] + slack
            and w["bbox"][1] >= box[1] - slack and w["bbox"][3] <= box[3] + slack]


def running_limits(layers: dict[int, dict], options: dict) -> dict[int, tuple[float, float]]:
    """Per page (top_limit, bottom_limit): words whose grid cell (x, y) holds a word on enough of the given pages, inside the top / bottom
    search zone, are template text (title block, footer) and are skipped. Position only; the text is ignored."""
    page, running = options["page"], options["running_text"]
    cell = running["cell_pt"]
    counts: Counter = Counter()
    for layer in layers.values():
        height = layer["height"]
        counts.update({(round(w["bbox"][0] / cell), round(w["bbox"][1] / cell)) for w in layer["words"]
                       if w["bbox"][3] <= height * running["top_zone_frac"] or w["bbox"][1] >= height * (1 - running["bottom_zone_frac"])})
    need = max(2, running["min_pages_frac"] * len(layers))
    limits = {}
    for number, layer in layers.items():
        height = layer["height"]
        top, bottom = height * page["header_band_frac"], height * (1.0 - page["footer_band_frac"])
        for w in layer["words"]:
            if counts[(round(w["bbox"][0] / cell), round(w["bbox"][1] / cell))] < need:
                continue
            if w["bbox"][3] <= height * running["top_zone_frac"]:
                top = max(top, w["bbox"][3])
            elif w["bbox"][1] >= height * (1 - running["bottom_zone_frac"]):
                bottom = min(bottom, w["bbox"][1])
        limits[number] = (top, bottom)
    return limits


def frame_zone(box: list[float], top: float, bottom: float, slack: float) -> str | None:
    """'header' / 'footer' for a "table" lying completely inside the running header / footer zone (page furniture), else None."""
    if box[3] <= top + slack:
        return "header"
    if box[1] >= bottom - slack:
        return "footer"
    return None


def ends_page_body(box: list[float], words: list[dict], height: float, limit: float, options: dict) -> dict:
    below = [w for w in words if w["bbox"][1] >= box[3] - options["boundary"]["word_slack_pt"] and w["bbox"][3] <= limit]
    gap = max(0.0, (limit - box[3]) / height)
    return {"words_below": len(below), "gap_frac": round(gap, 4), "ends": not below and gap <= options["boundary"]["bottom_gap_max_frac"]}


def starts_page_body(box: list[float], words: list[dict], height: float, limit: float, options: dict) -> dict:
    above = [w for w in words if w["bbox"][3] <= box[1] + options["boundary"]["word_slack_pt"] and w["bbox"][1] >= limit]
    gap = max(0.0, (box[1] - limit) / height)
    return {"words_above": len(above), "gap_frac": round(gap, 4), "starts": not above and gap <= options["boundary"]["top_gap_max_frac"]}


def x_extent_match(a: list[float], b: list[float], options: dict) -> dict:
    width = max(a[2] - a[0], b[2] - b[0], 1e-6)
    left, right = abs(a[0] - b[0]) / width, abs(a[2] - b[2]) / width
    tolerance = options["structure"]["x_tolerance_rel"]
    return {"left_delta_rel": round(left, 4), "right_delta_rel": round(right, 4), "match": left <= tolerance and right <= tolerance}


def text_lines(words: list[dict]) -> list[dict]:
    """Text lines (top to bottom) of words that carry a ``row`` id: [{"x0", "text", "n"}]."""
    rows: dict[Any, list[dict]] = {}
    for w in words:
        if str(w["text"]).strip():
            rows.setdefault(w.get("row"), []).append(w)
    lines = []
    for row in rows.values():
        row.sort(key=lambda w: w["bbox"][0])
        lines.append({"y": sum((w["bbox"][1] + w["bbox"][3]) / 2 for w in row) / len(row), "x0": row[0]["bbox"][0],
                      "text": norm_text(" ".join(str(w["text"]) for w in row)), "n": len(row)})
    return sorted(lines, key=lambda line: line["y"])


def header_prefix(words_a: list[dict], words_b: list[dict], width: float, options: dict, expected: Counter) -> dict:
    """Check the expected header against the same leading text on both PDF pages."""
    lines_a, lines_b = text_lines(words_a), text_lines(words_b)
    tolerance = options["continuity"]["header_x_tolerance_rel"] * max(width, 1e-6)
    seen: Counter = Counter()
    rows, words = 0, 0
    for line_a, line_b in zip(lines_a, lines_b):
        if line_a["text"] != line_b["text"] or abs(line_a["x0"] - line_b["x0"]) > tolerance:
            break
        seen += Counter(line_a["text"].split())
        rows += 1
        words += line_a["n"]
        if not seen < expected:
            break
    return {"rows": rows, "words": words, "repeated": seen == expected and words >= options["continuity"]["header_min_words"]}


# ---------------------------------------------------------------- grid helpers (pure; a table is a K1 table record)

def number_of(text: Any) -> float | None:
    cleaned = str(text or "").strip().replace(",", "")
    return float(cleaned) if re.fullmatch(r"-?\d+(\.\d+)?", cleaned) else None


def column_labels(grid: list[list[Any]], rows: int, num_cols: int) -> tuple[str, ...]:
    return tuple(norm_text(" ".join(str(row[c]) for row in grid[:rows] if c < len(row) and str(row[c]).strip()))
                 for c in range(num_cols))


def leading_header_rows(a: dict, b: dict, *, pdf_repeated: bool = False) -> int:
    """Drop a repeated header at the top of ``b``, leaving at least one data row."""
    n = a["header_rows"]
    if 0 < n == b["header_rows"] < len(b["grid"]):
        if [norm_row(row) for row in a["grid"][:n]] == [norm_row(row) for row in b["grid"][:n]]:
            return n
        if n > 1 and any(column_labels(a["grid"], n, a["num_cols"])) and (
                column_labels(a["grid"], n, a["num_cols"]) == column_labels(b["grid"], n, b["num_cols"])):
            return n
    if pdf_repeated:
        limit = min(max(n, 1), len(a["grid"]), len(b["grid"]) - 1)
        for k in range(limit, 0, -1):
            if all(header_like(row) for row in b["grid"][:k]) and (
                    [norm_row(row) for row in a["grid"][:k]] == [norm_row(row) for row in b["grid"][:k]]):
                return k
    return 0


def polluted_header_repeated(a: dict, b: dict, words_a: list[dict], words_b: list[dict], options: dict) -> bool:
    """True when ``b`` prints a clean 1-row header and ``a`` has the same column labels plus converter block spill."""
    if not (a["header_rows"] == 1 == b["header_rows"] and a["num_cols"] >= 4 and len(b["grid"]) > 1
            and header_like(b["grid"][0]) and all(norm_text(cell) for cell in b["grid"][0])):
        return False
    cols_a, cols_b = norm_row(a["grid"][0]), norm_row(b["grid"][0])
    exact = sum(left == right for left, right in zip(cols_a, cols_b))
    if exact < max(3, a["num_cols"] // 3) or not all(
            left == right or left.startswith(right + " ") for left, right in zip(cols_a, cols_b)):
        return False
    clean_tokens = Counter(token for cell in cols_b for token in cell.split())
    tokens_a = Counter(token for w in words_a for token in norm_text(w["text"]).split())
    tokens_b = Counter(token for w in words_b for token in norm_text(w["text"]).split())
    return len(clean_tokens) >= options["continuity"]["header_min_words"] and clean_tokens <= tokens_a and clean_tokens <= tokens_b


def ruled_vertical_edges(layer: dict | None, box: list[float], slack: float = 4.0) -> list[float]:
    """Clustered x-coordinates of vertical vector rules (continuous or per-row segments) spanning a table region."""
    rulings = (layer or {}).get("rulings")
    if not rulings:
        return []
    x0, y0, x1, y1 = box
    height = max(y1 - y0, 1.0)
    min_span = min(height * 0.6, max(8.0, 0.25 * height))
    segments: list[tuple[float, float, float]] = []
    for l, t, r, b in rulings:
        seg_t, seg_b = max(t, y0 - slack), min(b, y1 + slack)
        if seg_b - seg_t < 6.0:
            continue
        if r - l <= 2.5 and x0 - slack <= (l + r) / 2 <= x1 + slack:
            segments.append(((l + r) / 2, seg_t, seg_b))
        elif r - l > 15.0 and x0 - slack <= l and r <= x1 + slack:
            segments.append((l, seg_t, seg_b))
            segments.append((r, seg_t, seg_b))
    clusters: list[list[tuple[float, float, float]]] = []
    for seg in sorted(segments):
        if not clusters or seg[0] - clusters[-1][-1][0] > 4.0:
            clusters.append([seg])
        else:
            clusters[-1].append(seg)
    edges: list[float] = []
    for group in clusters:
        intervals = sorted((t, b) for _, t, b in group)
        covered = 0.0
        cur_t, cur_b = intervals[0]
        for nxt_t, nxt_b in intervals[1:]:
            if nxt_t <= cur_b + 1.5:
                cur_b = max(cur_b, nxt_b)
            else:
                covered += cur_b - cur_t
                cur_t, cur_b = nxt_t, nxt_b
        covered += cur_b - cur_t
        if covered >= min_span:
            edges.append(sum(x for x, _, _ in group) / len(group))
    return edges


def ruled_grid_corroborated(layer_a: dict | None, box_a: list[float], layer_b: dict | None, box_b: list[float],
                            num_cols: int, *, require_all_columns: bool = False) -> bool:
    """True when both PDF pages carry physical table rulings with matching outer borders and column dividers."""
    edges_a, edges_b = ruled_vertical_edges(layer_a, box_a), ruled_vertical_edges(layer_b, box_b)
    minimum = num_cols + 1 if require_all_columns else 2
    if len(edges_a) < minimum or len(edges_b) < minimum:
        return False
    if abs(edges_a[0] - edges_b[0]) > 5.0 or abs(edges_a[-1] - edges_b[-1]) > 5.0:
        return False
    shared = [left for left in edges_a if any(abs(left - right) <= 3.5 for right in edges_b)]
    return len(shared) >= minimum


def align_empty_ruled_columns(a: dict, b: dict, layer_a: dict | None, layer_b: dict | None,
                              options: dict) -> tuple[dict, list[int]] | None:
    """Pad physical ruled columns that have zero glyphs on a headerless continuation page.

    Applies only when both pages print matching vertical dividers for all ``a['num_cols']`` columns,
    every text-layer word inside ``b`` lies within one ruled column without crossing a divider, and
    the populated physical columns match ``b['grid']`` token-for-token per column.
    """
    from bisect import bisect_right

    if (layer_a is None or layer_b is None or not a.get("regions") or not b.get("regions")
            or not 2 <= b["num_cols"] < a["num_cols"] or not b.get("grid")
            or (b["header_rows"] and (b["header_rows"] != 1 or header_like(b["grid"][0])))
            or any(cell.get("col_span", 1) != 1 for cell in b.get("cells", ()))):
        return None
    box_a, box_b = a["regions"][-1]["bbox"], b["regions"][0]["bbox"]
    edges_a, edges_b = ruled_vertical_edges(layer_a, box_a), ruled_vertical_edges(layer_b, box_b)
    target_cols = a["num_cols"]
    if (len(edges_a) != target_cols + 1 or len(edges_b) != target_cols + 1
            or abs(edges_a[0] - edges_b[0]) > 5.0 or abs(edges_a[-1] - edges_b[-1]) > 5.0
            or any(abs(la - lb) > 3.5 for la, lb in zip(edges_a, edges_b))):
        return None
    inside_b = words_inside(box_b, layer_b["words"], options["boundary"]["word_slack_pt"])
    if not inside_b:
        return None
    col_tokens: list[Counter] = [Counter() for _ in range(target_cols)]
    for word in inside_b:
        text = str(word["text"]).strip()
        if not text:
            continue
        wx0, _, wx1, _ = word["bbox"]
        col = bisect_right(edges_b, (wx0 + wx1) / 2) - 1
        if not 0 <= col < target_cols or wx0 < edges_b[col] - 2.5 or wx1 > edges_b[col + 1] + 2.5:
            return None
        col_tokens[col].update(norm_text(text).split())
    populated = [c for c in range(target_cols) if col_tokens[c]]
    if len(populated) != b["num_cols"]:
        return None
    for src_col, dst_col in enumerate(populated):
        grid_tokens = Counter(tok for row in b["grid"] if src_col < len(row)
                              for tok in norm_text(row[src_col]).split())
        if grid_tokens != col_tokens[dst_col]:
            return None
    new_grid = []
    for row in b["grid"]:
        padded = [""] * target_cols
        for src_col, value in enumerate(row):
            padded[populated[src_col]] = value
        new_grid.append(padded)
    new_cells = [dict(cell, c=populated[cell["c"]]) for cell in copy.deepcopy(b["cells"])]
    new_parts = copy.deepcopy(b["parts"])
    for part in new_parts:
        if "cell_sources" in part:
            part["cell_sources"] = [dict(src, c=populated[src["c"]]) for src in part["cell_sources"]]
    aligned = dict(b, num_cols=target_cols, grid=new_grid, cells=new_cells, parts=new_parts,
                   rows_text=[row_text([""] * target_cols, row) for row in new_grid])
    missing = [c for c in range(target_cols) if c not in set(populated)]
    return aligned, missing


def body_schema_continues(anchor: dict, a: dict, b: dict) -> bool:
    """True when a headerless second part continues either a numeric-column data table or a disjoint key-value card."""
    header_count = anchor["header_rows"] or (1 if anchor["grid"] and header_like(anchor["grid"][0]) else 0)
    body_a = anchor["grid"][header_count:]
    if header_count and body_a and b["grid"] and not header_like(b["grid"][0]):
        num_cols_a = {c for c in range(anchor["num_cols"])
                      if sum(number_of(row[c]) is not None for row in body_a if c < len(row)) * 2 >= len(body_a)}
        num_cols_b = {c for c in range(b["num_cols"]) if c < len(b["grid"][0]) and number_of(b["grid"][0][c]) is not None}
        if num_cols_a and num_cols_b and num_cols_b <= num_cols_a:
            return True
    if a["num_cols"] == 2 and len(a["grid"]) >= 2 and len(b["grid"]) >= 1:
        def row_key(row: list[str]) -> str:
            for cell in row:
                cleaned = str(cell or "").strip()
                if cleaned.endswith(":") and len(cleaned.split()) <= 6:
                    return norm_text(cleaned.rstrip(":"))
            return ""
        keys_a = [k for row in a["grid"] if (k := row_key(row))]
        keys_b = [k for row in b["grid"] if (k := row_key(row))]
        if (len(keys_a) >= max(2, (len(a["grid"]) + 1) // 2)
                and len(keys_b) >= max(1, (len(b["grid"]) + 1) // 2)
                and set(keys_a).isdisjoint(keys_b)):
            return True
    return False


def series_check(a: dict, b: dict, dropped: int, options: dict) -> dict:
    """Numeric columns of ``a`` that run monotonically over at least ``series_min_rows`` rows and whether ``b`` continues or restarts them."""
    need = options["continuity"]["series_min_rows"]
    continues, restarts = [], []
    for column in range(a["num_cols"]):
        values = [v for v in (number_of(row[column]) for row in a["grid"][a["header_rows"]:] if column < len(row)) if v is not None]
        if len(values) < need or len(set(values)) < 2:
            continue
        increasing = all(x <= y for x, y in zip(values, values[1:]))
        decreasing = all(x >= y for x, y in zip(values, values[1:]))
        if not (increasing or decreasing):
            continue
        first = next((v for v in (number_of(row[column]) for row in b["grid"][dropped:dropped + 2] if column < len(row)) if v is not None), None)
        if first is None or first == values[-1]:
            continue
        (continues if (first > values[-1]) == increasing else restarts).append(column)
    return {"continues": continues, "restarts": restarts}


def header_like(row: list[str]) -> bool:
    """A row that can be a header: some text and no number in any cell."""
    return any(str(cell).strip() for cell in row) and all(number_of(cell) is None for cell in row)


def sequential_columns(table: dict) -> set[int]:
    return {column for column, label in enumerate(labels_of(table))
            if re.match(r"^(?:measured depth|depth|md|tvd|station|footage|row no\.?|step)(?:\b|$)", norm_text(label))}


CONTINUED = re.compile(r"(?:(.*?)\s+)?(?:\(\s*continued\s*\)|continued\.?|\(\s*cont\.\s*\))$", re.I)


def continuation_caption(previous, current, box_a, box_b):
    """Identify a continuation label above the second table and match a named caption if printed."""
    def nearby(layer, box):
        reach = min(30, layer["height"] * .045)
        return [line for line in text_lines(layer["words"]) if box[1] - reach <= line["y"] < box[1] - 2
                and box[0] - 6 <= line["x0"] < box[2]]

    before, after = nearby(previous, box_a), nearby(current, box_b)
    if not after or not (match := CONTINUED.fullmatch(after[-1]["text"])):
        return None
    caption = (match[1] or "").rstrip(" -–:").strip()
    if caption and not any(line["text"].rstrip(" -–:") == caption
                           or (prior := CONTINUED.fullmatch(line["text"])) and (prior[1] or "").rstrip(" -–:") == caption
                           for line in before):
        return None
    return after[-1]


def regular_seam(a, b, anchor, dropped, options):
    """Require the same observed numeric step on both sides and through the page break."""
    needed = max(3, options["continuity"]["series_min_rows"])
    for column in sequential_columns(anchor):
        left = [number_of(row[column]) for row in a["grid"][a["header_rows"]:]][-needed:]
        right = [number_of(row[column]) for row in b["grid"][dropped:dropped + 3]]
        values = [*left, *right]
        if len(left) != needed or len(right) != 3 or any(value is None for value in values):
            continue
        step = values[1] - values[0]
        if step and all(abs((y - x) - step) <= max(abs(step) * .02, 1e-7) for x, y in zip(values, values[1:])):
            return True
    return False


def source_of(table: dict) -> str:
    source = str(table["parts"][0]["source_ref"])
    return source.split(":", 1)[0] if ":" in source else "docling"


# ---------------------------------------------------------------- decision for one pair

def assess_pair(a: dict, b: dict, layer_a: dict | None, layer_b: dict | None, limits: dict[int, tuple[float, float]], options: dict, *,
                anchor: dict | None = None, anchor_layer: dict | None = None) -> dict:
    """Decide for table ``a`` (last of page p) and table ``b`` (first of page p+1). Returns {decision, reasons, evidence, dropped_header_rows}."""
    header_table = anchor if anchor is not None and anchor["num_cols"] == a["num_cols"] and anchor["header_rows"] else a
    header_layer = anchor_layer if header_table is not a and anchor_layer is not None else layer_a
    evidence: dict[str, Any] = {"pages": [a["regions"][-1]["page"], b["regions"][0]["page"]], "num_cols": [a["num_cols"], b["num_cols"]],
                                "rows": [a["num_rows"], b["num_rows"]], "header_rows": [a["header_rows"], b["header_rows"]]}
    blocking: list[str] = []
    inside_a: list[dict] = []
    inside_b: list[dict] = []
    inside_header: list[dict] = []
    if len(a["regions"]) > 1 or len(b["regions"]) > 1:
        blocking.append("already_multipage")
    if a["num_rows"] == 0 or b["num_rows"] == 0 or not a["grid"] or not b["grid"]:
        blocking.append("empty_table")
    if source_of(a) not in options["sources"] or source_of(b) not in options["sources"]:
        blocking.append("source_not_supported")
    if a["num_cols"] != b["num_cols"]:
        blocking.append("column_count_differs")
    if layer_a is None or layer_b is None:
        blocking.append("pdf_unreadable")
    else:
        evidence["rotation"] = [layer_a["rotation"], layer_b["rotation"]]
        frame_rotations = [0 if layer.get("normalized") else layer["rotation"] for layer in (layer_a, layer_b)]
        if any(layer.get("normalized") for layer in (layer_a, layer_b)):
            evidence["normalized"] = [bool(layer.get("normalized")) for layer in (layer_a, layer_b)]
        if any(rotation not in options["rotations"] for rotation in frame_rotations):
            blocking.append("rotation_unsupported")
        elif frame_rotations[0] != frame_rotations[1]:
            blocking.append("rotation_differs")
        tolerance = options["page"]["page_size_tolerance_pt"]
        if abs(layer_a["width"] - layer_b["width"]) > tolerance or abs(layer_a["height"] - layer_b["height"]) > tolerance:
            blocking.append("page_size_differs")
        box_a, box_b = a["regions"][-1]["bbox"], b["regions"][0]["bbox"]
        minimum = options["structure"]["min_region_words"]
        inside_a = words_inside(box_a, layer_a["words"], options["boundary"]["word_slack_pt"])
        inside_b = words_inside(box_b, layer_b["words"], options["boundary"]["word_slack_pt"])
        inside_header = (words_inside(header_table["regions"][0]["bbox"], header_layer["words"], options["boundary"]["word_slack_pt"])
                         if header_table is not a and header_layer is not None else inside_a)
        evidence["words_in_region"] = [len(inside_a), len(inside_b)]
        if len(inside_a) < minimum or len(inside_b) < minimum:
            blocking.append("no_text_layer")
        end = ends_page_body(box_a, layer_a["words"], layer_a["height"], limits[a["regions"][-1]["page"]][1], options)
        words_b = layer_b["words"]
        if options["continuity"].get("require_source_proof"):
            caption = continuation_caption(layer_a, layer_b, box_a, box_b)
            if caption:
                evidence["continuation_caption"] = caption["text"]
                words_b = [w for w in words_b if not (abs((w["bbox"][1] + w["bbox"][3]) / 2 - caption["y"]) < 2.5
                                                       and caption["x0"] - 1 <= w["bbox"][0] < box_b[2])]
        start = starts_page_body(box_b, words_b, layer_b["height"], limits[b["regions"][0]["page"]][0], options)
        extent = x_extent_match(box_a, box_b, options)
        evidence.update(ends_page_body=end, starts_page_body=start, x_extent=extent)
        if not end["ends"]:
            blocking.append("a_not_at_page_end")
        if not start["starts"]:
            blocking.append("b_not_at_page_start")
        if not extent["match"]:
            blocking.append("x_extent_differs")
    dropped = 0
    prefix = None
    polluted_header = False
    if not any(reason in blocking for reason in ("already_multipage", "empty_table", "column_count_differs", "pdf_unreadable")):
        expected = Counter(token for cell in header_table["cells"] if cell["r"] < header_table["header_rows"]
                           for token in norm_text(cell["text"]).split())
        width = header_table["regions"][-1]["bbox"][2] - header_table["regions"][-1]["bbox"][0]
        prefix = header_prefix(inside_header, inside_b, width, options, expected)
        if not prefix["repeated"] and header_table["header_rows"] > 1 and header_like(header_table["grid"][0]) and not header_like(header_table["grid"][1]):
            expected_first = Counter(token for cell in header_table["grid"][0] for token in norm_text(cell).split())
            first_prefix = header_prefix(inside_header, inside_b, width, options, expected_first)
            if first_prefix["repeated"] and len(b["grid"]) > 1 and norm_row(header_table["grid"][0]) == norm_row(b["grid"][0]):
                prefix = first_prefix
        dropped = leading_header_rows(header_table, b, pdf_repeated=prefix["repeated"]) if prefix["repeated"] else 0
        if not prefix["repeated"] and polluted_header_repeated(header_table, b, inside_header, inside_b, options):
            polluted_header = True
            dropped = 1
        evidence["header_text_layer"] = {"rows": prefix["rows"], "words": prefix["words"],
                                         "repeated": prefix["repeated"] or polluted_header, "grid_rows_dropped": dropped}
        series = series_check(a, b, dropped, options)
        evidence["series"] = series
        if series["restarts"]:
            blocking.append("series_restarts")
        if dropped and any(cell["r"] < dropped < cell["r"] + cell["row_span"] for cell in b["cells"]):
            blocking.append("header_cell_spans_body")
    if blocking:
        return {"decision": "separate", "reasons": sorted(set(blocking), key=REASONS_SEPARATE.index), "evidence": evidence, "dropped_header_rows": 0}
    signals, conflicts = [], []
    if (prefix and prefix["repeated"]) or polluted_header:
        if dropped:
            signals.append("header_repeated")
        else:
            conflicts.append("header_repeated_on_pdf_not_in_grid")  # the PDF repeats a header the grid cannot drop cleanly: do not guess
    if a["num_rows"] == a["header_rows"] >= 1 and not dropped and all(header_like(row) for row in a["grid"]):
        signals.append("orphan_header")
    evidence["signals"] = signals
    if conflicts:
        return {"decision": "uncertain", "reasons": conflicts + ["structure_matches"], "evidence": evidence, "dropped_header_rows": 0}
    if not signals:
        return {"decision": "uncertain", "reasons": ["no_continuation_signal", "structure_matches"], "evidence": evidence, "dropped_header_rows": 0}
    reasons = ["ends_page_body", "starts_page_body", "columns_equal", "x_extent_match"] + signals
    if evidence["series"]["continues"]:
        reasons.append("series_continues")
    return {"decision": "joined", "reasons": reasons, "evidence": evidence, "dropped_header_rows": dropped}


# ---------------------------------------------------------------- planning over one document

def candidate_pairs(tables: list[dict], frames: set[str]) -> list[tuple[dict, dict]]:
    """(last table ending page p, first table starting page p+1) for every consecutive page pair; frame tables are left out."""
    ending: dict[int, list[dict]] = {}
    starting: dict[int, list[dict]] = {}
    for table in tables:
        if table["table_id"] in frames or not table["regions"]:
            continue
        ending.setdefault(table["regions"][-1]["page"], []).append(table)
        starting.setdefault(table["regions"][0]["page"], []).append(table)
    pairs = []
    for page in sorted(ending):
        if page + 1 in starting:
            last = max(ending[page], key=lambda t: (t["regions"][-1]["bbox"][3], t["table_id"]))
            first = min(starting[page + 1], key=lambda t: (t["regions"][0]["bbox"][1], t["table_id"]))
            if last["table_id"] != first["table_id"]:
                pairs.append((last, first))
    return pairs


def sample_pages(count: int, needed: set[int], maximum: int) -> list[int]:
    """Deterministic page set for the running-text statistics: every page of a short document, else the needed pages plus evenly spaced others."""
    every = list(range(1, count + 1))
    if len(every) <= maximum:
        return every
    others = [page for page in every if page not in needed]
    room = max(0, maximum - len(needed))
    return sorted(needed | {others[int(i * len(others) / room)] for i in range(room)}) if room else sorted(needed)


def plan_joins(tables: list[dict], read_page: Callable[[int], dict], page_count: int, options: dict, *,
               report_contexts: dict[int, dict] | None = None,
               source_identity: Callable[[dict], dict[str, tuple[str, ...]]] | None = None) -> dict[str, Any]:
    """Decide every candidate pair of one document. ``read_page(n)`` returns the source page layer (words, height, width, rotation).

    Returns {"decisions": [...], "groups": [[table, ...], ...], "error": str | None}. A group of two or more tables is to be joined."""
    pairs = candidate_pairs(tables, set())
    if not pairs:
        return {"decisions": [], "groups": [], "error": None}
    needed = {page for a, b in pairs for page in (a["regions"][-1]["page"], b["regions"][0]["page"])}
    try:
        layers = {n: read_page(n) for n in sample_pages(page_count, needed, options["running_text"]["max_pages"])}
    except Exception as error:  # an unreadable PDF never stops the export: nothing is joined and the reason is recorded
        decisions = [{"a": a["table_id"], "b": b["table_id"], "pages": [a["regions"][-1]["page"], b["regions"][0]["page"]], "decision": "separate",
                      "reasons": ["pdf_unreadable"], "evidence": {}, "dropped_header_rows": 0} for a, b in pairs]
        return {"decisions": decisions, "groups": [], "error": f"{type(error).__name__}: {error}"}
    limits = running_limits(layers, options)
    frames = {t["table_id"] for t in tables if t["regions"] and len({r["page"] for r in t["regions"]}) == 1
              and t["regions"][0]["page"] in limits
              and frame_zone(t["regions"][0]["bbox"], *limits[t["regions"][0]["page"]], options["page"]["frame_slack_pt"])}
    decisions = []
    contexts = report_contexts or {}
    identities: dict[int, dict[str, tuple[str, ...]]] = {}
    anchors: dict[str, dict] = {}
    aligned_by_id: dict[str, dict] = {}
    for a, b in candidate_pairs(tables, frames):
        a_eff = aligned_by_id.get(a["table_id"], a)
        first, second = a_eff["regions"][-1]["page"], b["regions"][0]["page"]
        context_a, context_b = contexts.get(first, {}), contexts.get(second, {})
        changed = [key for key in ("report_date", "well") if context_a.get(key) and context_b.get(key)
                   and norm_text(context_a[key]) != norm_text(context_b[key])]
        if changed:
            result = {"decision": "separate", "reasons": ["report_context_differs"], "dropped_header_rows": 0,
                      "evidence": {"pages": [first, second], "different_fields": changed}}
        else:
            anchor = anchors.get(a["table_id"], a_eff)
            anchor_page = anchor["regions"][0]["page"] if anchor["regions"] else first
            padded = align_empty_ruled_columns(a_eff, b, layers.get(first), layers.get(second), options)
            b_eff = padded[0] if padded is not None else b
            result = assess_pair(a_eff, b_eff, layers.get(first), layers.get(second), limits, options,
                                 anchor=anchor, anchor_layer=layers.get(anchor_page))
            same_report = bool(context_a.get("well") and context_a.get("report_date") and context_a == context_b)
            same_well = bool(context_a.get("well") and context_a == context_b)
            if source_identity is not None and result["decision"] != "separate":
                for number in (first, second):
                    if number not in identities:
                        identities[number] = source_identity(layers[number])
                left, right = identities[first], identities[second]
                fields = sorted(key for key in left.keys() & right.keys() if set(left[key]).isdisjoint(right[key]))
                if fields:
                    result.update(decision="separate", reasons=["source_report_identity_differs"], dropped_header_rows=0)
                    result["evidence"]["source_report_identities"] = [left, right]
                    result["evidence"]["different_fields"] = fields
                else:
                    shared = {key for key in left.keys() & right.keys() if len(left[key]) == 1 and left[key] == right[key]}
                    same_report = same_report or "well" in shared and bool(
                        shared & {"printed_report_date", "report_for", "period", "report_number", "report_reference_date"})
                    same_well = same_well or "well" in shared
            rendered_body_header = (
                b_eff["header_rows"] == 1 and bool(b_eff["grid"]) and bool(b_eff["grid"][0])
                and (all(number_of(value) is not None for value in b_eff["grid"][0])
                     or (not header_like(b_eff["grid"][0]) and body_schema_continues(anchor, a_eff, b_eff))
                     or (a_eff["num_cols"] == 2 and body_schema_continues(anchor, a_eff, b_eff)))
            )
            if options["continuity"].get("require_source_proof") and result["decision"] != "separate":
                proof = result["evidence"]
                box_a, box_b = a_eff["regions"][-1]["bbox"], b_eff["regions"][0]["bbox"]
                repeated = "header_repeated" in result["reasons"] or "orphan_header" in result["reasons"]
                headerless = not b_eff["header_rows"] or rendered_body_header
                marker = proof.get("continuation_caption") and (repeated or headerless and (same_report or same_well))
                sequential = same_report and (repeated or headerless) and regular_seam(
                    a_eff, b_eff, anchor, result["dropped_header_rows"], options)
                ruled_repeated = repeated and (
                    ruled_grid_corroborated(layers.get(first), box_a, layers.get(second), box_b, a_eff["num_cols"])
                    or same_well
                )
                ruled_headerless = (
                    not repeated and headerless and result["reasons"][0] == "no_continuation_signal"
                    and ruled_grid_corroborated(layers.get(first), box_a, layers.get(second), box_b, a_eff["num_cols"],
                                                require_all_columns=True)
                    and body_schema_continues(anchor, a_eff, b_eff)
                )
                if marker or sequential:
                    if result["decision"] == "joined" or "no_continuation_signal" in result["reasons"]:
                        result.update(decision="joined", reasons=["printed_continuation" if marker else "regular_sequence_within_report"])
                        if rendered_body_header and not result["dropped_header_rows"]:
                            proof["rendered_body_header_rows"] = 1
                elif ruled_repeated and result["decision"] == "joined":
                    if "ruled_header_continuation" not in result["reasons"]:
                        result["reasons"] = [*result["reasons"], "ruled_header_continuation"]
                elif ruled_headerless:
                    result.update(decision="joined", reasons=["ruled_body_continuation"], dropped_header_rows=0)
                    if rendered_body_header:
                        proof["rendered_body_header_rows"] = 1
                elif result["decision"] == "joined":
                    result.update(decision="uncertain", reasons=["no_independent_continuation_proof"], dropped_header_rows=0)
            elif (result["decision"] == "uncertain" and result["reasons"][0] == "no_continuation_signal"
                    and (same_report or same_well) and (not b_eff["header_rows"] or rendered_body_header)
                    and sequential_columns(anchor).intersection(result["evidence"]["series"]["continues"])):
                result.update(decision="joined", reasons=["headerless_monotonic_series_within_report"], dropped_header_rows=0)
                if rendered_body_header:
                    result["evidence"]["rendered_body_header_rows"] = 1
            if padded is not None and result["decision"] == "joined":
                result["evidence"]["empty_ruled_columns"] = padded[1]
                aligned_by_id[b["table_id"]] = b_eff
        if result["decision"] == "joined":
            anchors[b["table_id"]] = anchors.get(a["table_id"], a_eff)
        decisions.append({"a": a["table_id"], "b": b["table_id"], "pages": [first, second], **result})
    by_id = {t["table_id"]: aligned_by_id.get(t["table_id"], t) for t in tables}
    groups: list[list[dict]] = []
    for decision in decisions:
        if decision["decision"] != "joined":
            continue
        a, b = by_id[decision["a"]], by_id[decision["b"]]
        if groups and groups[-1][-1]["table_id"] == a["table_id"]:
            groups[-1].append(b)
        else:
            groups.append([a, b])
    return {"decisions": decisions, "groups": groups, "error": None, "frames": sorted(frames)}


# ---------------------------------------------------------------- assembling the K1 tables

def token_bag(grid: list[list[str]]) -> Counter:
    return Counter(token for row in grid for cell in row for token in norm_text(cell).split())


def labels_of(table: dict) -> list[str]:
    return [" / ".join(dict.fromkeys(row[c] for row in table["grid"][:table["header_rows"]] if c < len(row) and row[c]))
            for c in range(table["num_cols"])]


def row_text(labels: list[str], row: list[str]) -> str:
    return "; ".join(f"{labels[c]}: {value}" if labels[c] else value for c, value in enumerate(row))


def apply_groups(tables: list[dict], plan: dict[str, Any], options: dict) -> tuple[list[dict], dict[str, dict], list[dict]]:
    """Assemble the planned groups. Returns (tables, absorbed, failures): ``tables`` keeps the order and ids of the tables that are not absorbed,
    ``absorbed[logical_id]`` = {table_id, owner, offset, dropped, rows} for every table that joined an earlier one.

    A group is assembled only when the token multiset of the joined grid plus the dropped header rows equals that of its parts; otherwise it is
    left separate and reported as ``invariant_failed`` (no data is ever dropped silently)."""
    decisions = {(d["a"], d["b"]): d for d in plan["decisions"]}
    replaced: dict[str, dict] = {}
    absorbed: dict[str, dict] = {}
    failures: list[dict] = []
    for group in plan["groups"]:
        first = group[0]
        grid = [list(row) for row in first["grid"]]
        cells = copy.deepcopy(first["cells"])
        rows_text = list(first["rows_text"])
        parts = copy.deepcopy(first["parts"])
        regions = list(first["regions"])
        labels = labels_of(first)
        reasons = set(decisions[(group[0]["table_id"], group[1]["table_id"])]["reasons"])
        dropped_bag: Counter = Counter()
        moved: dict[str, dict] = {}
        for previous, table in zip(group, group[1:]):
            decision = decisions[(previous["table_id"], table["table_id"])]
            dropped = decision["dropped_header_rows"]
            reasons.update(decision["reasons"])
            offset = len(grid)
            if len(table["grid"]) != table["num_rows"]:
                failures.append({"table_id": first["table_id"], "reason": "invariant_failed", "detail": "grid rows differ from num_rows"})
                moved = {}
                break
            grid.extend(list(row) for row in table["grid"][dropped:])
            dropped_bag.update(token_bag(table["grid"][:dropped]))
            body_header = decision["evidence"].get("rendered_body_header_rows", 0)
            cells.extend(dict(cell, r=cell["r"] - dropped + offset, is_header=cell["is_header"] and cell["r"] >= body_header)
                         for cell in copy.deepcopy(table["cells"]) if cell["r"] >= dropped)
            rows_text.extend(row_text(labels, row) for row in table["grid"][dropped:])
            parts.append(dict(table["parts"][0], row_start=offset, row_end=offset + len(table["grid"]) - dropped,
                              header=[list(row) for row in table["grid"][:dropped]]))
            if "cell_sources" in parts[-1]:
                parts[-1]["cell_sources"] = [dict(cell, r=cell["r"] - dropped + offset)
                                             for cell in parts[-1]["cell_sources"] if cell["r"] >= dropped]
            regions.extend(table["regions"])
            moved[table["logical_id"]] = {"table_id": table["table_id"], "owner": first["table_id"], "offset": offset, "dropped": dropped,
                                          "rows": len(table["grid"]) - dropped}
            if body_header:
                parts[-1]["rendered_body_header_rows"] = body_header
                moved[table["logical_id"]]["rendered_body_header_rows"] = body_header
        if moved:
            before = Counter()
            for part in group:
                before.update(token_bag(part["grid"]))
            if token_bag(grid) + dropped_bag != before:
                failures.append({"table_id": first["table_id"], "reason": "invariant_failed", "detail": "token multiset differs"})
                moved = {}
        if not moved:
            for previous, table in zip(group, group[1:]):
                decisions[(previous["table_id"], table["table_id"])].update(decision="separate", reasons=["invariant_failed"], dropped_header_rows=0)
            continue
        joined = dict(first, pages=sorted({r["page"] for r in regions}), grid=grid, num_rows=len(grid), cells=cells, parts=parts, regions=regions,
                      rows_text=rows_text, join={"status": "joined", "reasons": sorted(reasons)})
        replaced[first["table_id"]] = joined
        absorbed.update(moved)
    owner_of = {entry["table_id"]: entry["owner"] for entry in absorbed.values()}
    marks = uncertain_marks(plan["decisions"], owner_of)
    result = []
    for table in tables:
        if table["table_id"] in owner_of:
            continue
        table = replaced.get(table["table_id"], table)
        if table["table_id"] in marks:
            status = "uncertain" if table["join"]["status"] == "single" else table["join"]["status"]
            table = dict(table, join={"status": status, "reasons": sorted(set(table["join"]["reasons"]) | set(marks[table["table_id"]]))})
        result.append(table)
    return result, absorbed, failures


def uncertain_marks(decisions: list[dict], owner_of: dict[str, str]) -> dict[str, list[str]]:
    """Entries for the K1 ``join.reasons`` of the tables at the two ends of an ``uncertain`` pair (``uncertain_next:<id>:<reason>``); an absorbed
    table is replaced by the table it joined."""
    marks: dict[str, list[str]] = {}
    for d in decisions:
        if d["decision"] != "uncertain":
            continue
        a, b = owner_of.get(d["a"], d["a"]), owner_of.get(d["b"], d["b"])
        if a != b:
            marks.setdefault(a, []).append(f"uncertain_next:{b}:{d['reasons'][0]}")
            marks.setdefault(b, []).append(f"uncertain_previous:{a}:{d['reasons'][0]}")
    return {key: sorted(set(value)) for key, value in marks.items()}


def summarize(plan: dict[str, Any], absorbed: dict[str, dict], failures: list[dict]) -> dict[str, Any]:
    decisions = plan["decisions"]
    return {"pairs": len(decisions), "by_decision": dict(sorted(Counter(d["decision"] for d in decisions).items())),
            "by_reason": dict(sorted(Counter(r for d in decisions for r in d["reasons"] if d["decision"] != "joined").items())),
            "joined_groups": len(plan["groups"]) - len(failures), "absorbed_tables": len(absorbed),
            "failures": failures, "error": plan.get("error")}


def join_tables(tables: list[dict], pdf: Path, page_count: int, options: dict, *,
                page_rotations: dict[int, int] | None = None,
                report_contexts: dict[int, dict] | None = None, excluded_pages=()) -> tuple[list[dict], dict[str, dict], dict[str, Any]]:
    """Plan and apply the joins of one document. Returns (tables, absorbed, report); the report is a sidecar and never part of the package."""
    from .text_layer import source_page
    from .report_fields import source_report_identity
    cache: dict[int, dict] = {}
    rotations = page_rotations or {}

    def read_page(number: int) -> dict:
        if number not in cache:
            cache[number] = source_page(pdf, number, displayed_origin=True, rotation_override=rotations.get(number))
            if number in rotations:
                cache[number]["normalized"] = True
        return cache[number]

    try:
        candidates = [table for table in tables if not set(table["pages"]).intersection(excluded_pages)]
        plan = plan_joins(candidates, read_page, page_count, options, report_contexts=report_contexts,
                          source_identity=source_report_identity)
        result, absorbed, failures = apply_groups(tables, plan, options)
    except Exception as error:  # failure isolation: one document that cannot be judged never stops the export and never gets half a join
        report = {"decisions": [], "frames": [], "absorbed": {}, "summary": {"pairs": 0, "by_decision": {}, "by_reason": {}, "joined_groups": 0,
                                                                         "absorbed_tables": 0, "failures": [], "error": f"{type(error).__name__}: {error}"}}
        return tables, {}, report
    report = {"decisions": plan["decisions"], "frames": plan.get("frames", []), "summary": summarize(plan, absorbed, failures),
              "absorbed": {logical: dict(entry) for logical, entry in sorted(absorbed.items())}}
    return result, absorbed, report
