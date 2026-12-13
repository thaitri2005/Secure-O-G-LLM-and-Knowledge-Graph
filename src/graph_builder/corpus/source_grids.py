"""Recover unclaimed ruled text tables using their printed geometry and two PDF readers."""
from __future__ import annotations

from collections import defaultdict
import re

from ..ingestion.tables import table_views
from ..ingestion.tables import table_row_texts
from ..ingestion.scoring import bbox_iou
from . import complex_grids, rendered_grids
from .column_alignment import comparison, independently_readable
from .numeric_cells import compact
from .ops_tables import chunk_template, grid_table_record, table_chunks
from .ruled_geometry import conservative_replacement
from .text_layer import source_page

RULE = "source_grids"
PREFIX = f"textlayer:{RULE}:"
NUMERIC = re.compile(r"(?<!\w)[+−-]?\d+(?:[.,:]\d+)*(?!\w)")
MEASUREMENT = re.compile(r"[+−-]?\d+(?:[.,:/]\d+)*(?:\s*[°%\w./'-]{1,12})?", re.I)


def plausible_grid(grid):
    """Only rectangular data tables with a printed heading row and body values are eligible."""
    if len(grid) < 2 or len(grid[0]) < 2:
        return False
    width = len(grid[0])
    labels = [comparison(value).casefold() for value in grid[0] if value]
    return (len(labels) >= 2 and len(labels) * 2 >= width and len(set(labels)) == len(labels)
            and sum(any(letter.isalpha() for letter in label) for label in labels) >= 2
            and all(len(row) == width and sum(bool(value) for value in row) >= 2 for row in grid[1:])
            and any(NUMERIC.search(value) for row in grid[1:] for value in row))


def intersects(a, b):
    return min(a[2], b[2]) - max(a[0], b[0]) > 1 and min(a[3], b[3]) - max(a[1], b[1]) > 1


def ruled_grids(page):
    drawings = page.get_drawings()
    if not complex_grids.has_grid_drawings(drawings):
        return
    yield from physical_grids(page.find_tables(strategy="lines", paths=drawings).tables)


def physical_grids(tables):
    for table in tables:
        boxes = [row.cells for row in table.rows]
        # A missing physical box indicates a merged or unproven grid position.
        if not boxes or not all(boxes[0]) or any(len(row) != len(boxes[0]) or not all(row) for row in boxes):
            continue
        grid = [[compact(value) for value in row] for row in table.extract()]
        if plausible_grid(grid) and all("|" not in value for row in grid for value in row):
            yield {"bbox": list(table.bbox), "grid": grid, "cell_boxes": boxes}


def table_panels(pdf, page, allow_complex, geometry_gate=None, *, allow_borderless=False):
    occupied = []
    has_raster = bool(allow_complex and page is not None and rendered_grids.has_raster_rules_hint(page))
    raw_items = list(complex_grids.panels(pdf, page, allow_complex, geometry_gate, allow_borderless=allow_borderless))
    raw_boxes = [
        (idx, list(t.bbox) if p is None else p.get("bbox"))
        for idx, (t, p) in enumerate(raw_items)
        if t is not None or (p is not None and p.get("bbox") is not None)
    ]
    for idx, (table, panel) in enumerate(raw_items):
        if panel is None:
            tbox = list(table.bbox)
            if (geometry_gate is not None and not has_raster and not geometry_gate(tbox)
                    and not any(j != idx and intersects(tbox, obox) for j, obox in raw_boxes)):
                continue
            for ruled in physical_grids([table]):
                occupied.append(ruled["bbox"])
                yield ruled
            continue
        headers = panel["header_rows"]
        grid = panel["grid"]
        labels = [" ".join(row[c] for row in grid[:headers] if row[c]) for c in range(len(grid[0]))]
        if headers > 1 and any(NUMERIC.fullmatch(value) for row in grid[:headers] for value in row):
            continue
        # A boxed report can have rows and columns without having column headings or data cells.
        if any(len(label.split()) > 12 for label in labels) or not any(
                MEASUREMENT.fullmatch(value) for row in grid[headers:] for value in row):
            continue
        if plausible_grid([labels, *grid[headers:]]):
            occupied.append(panel["bbox"])
            yield panel

    def unclaimed(box):
        return (not any(intersects(box, other) for other in occupied)
                and (geometry_gate is None or geometry_gate(box, aligned=True)))

    if allow_complex and page is not None:
        for panel in rendered_grids.panels(pdf, page, unclaimed):
            if plausible_grid(panel["grid"]):
                yield dict(panel, rule=complex_grids.RULE)


def independently_proven(page, panel, pdfium_words):
    """Both readers must read the same whole cell. This also checks that empty cells stay empty."""
    words = [(w[4], w[:4]) for w in page.get_text("words", clip=panel["bbox"], sort=True)]
    return independently_readable(panel, words) and independently_readable(panel, pdfium_words)


def row_content(row):
    # A converter can introduce a word break inside a printed glyph run.
    # The result still needs the full character sequence in every row.
    return "".join(comparison(" ".join(row)).split())


def lossless_repair(native, printed):
    """Repartition a row only when its non-whitespace characters match the printed row in order."""
    return (len(native) == len(printed) and [list(map(comparison, row)) for row in native]
            != [list(map(comparison, row)) for row in printed]
            and all(row_content(a) == row_content(b) for a, b in zip(native, printed, strict=True)))


def template_for_repair(chunks, grid, page):
    from .qa.crossrep import parse_table_chunk

    if not chunks:
        return None
    next_row, caption = 1, None
    header = [comparison(value) for value in grid[0]]
    for chunk in chunks:
        if chunk["pages"] != [page] or chunk["row_start"] != next_row:
            return None
        parsed = parse_table_chunk(chunk["text"])
        if not parsed["separator_ok"] or parsed["stray"] or list(map(comparison, parsed["header"])) != header:
            return None
        next_row = chunk["row_end"]
        if [[comparison(value) for value in row] for row in parsed["rows"]] != [
                [comparison(value) for value in row] for row in grid[chunk["row_start"]:next_row]]:
            return None
        if parsed["caption"]:
            if caption is not None and caption != parsed["caption"]:
                return None
            caption = parsed["caption"]
    if next_row == len(grid):
        return dict(chunk_template(chunks[0]), ocr=False), "\n".join(caption or ())
    return None


def replacement_for(region, candidate, table, get_native, children, page):
    if candidate.get("rule") == complex_grids.RULE:
        ocr_flag = bool(children and children[0].get("ocr"))
        found = conservative_replacement(candidate, table, children, page, ocr=ocr_flag)
        return (dict(found[0], ocr=False), found[1]) if found is not None else None
    if not table["source_ref"].startswith("#/tables/") or table["header_rows"] != 1 or len(table["regions"]) != 1:
        return None
    if any(abs(a - b) > 2 for a, b in zip(region, candidate["bbox"], strict=True)):
        return None
    item = get_native().get(table["source_ref"])
    if item is None or len(item.prov) != 1 or item.prov[0].page_no != page:
        return None
    native, _, _, _ = table_views(item)
    if not lossless_repair(native, candidate["grid"]):
        return None
    return template_for_repair(children, native, page)


def _cluster_positions(values: list[float], tolerance: float = 3.5) -> list[float]:
    groups: list[list[float]] = []
    for value in sorted(values):
        if not groups or value - groups[-1][-1] > tolerance:
            groups.append([value])
        else:
            groups[-1].append(value)
    return [round(sum(group) / len(group), 2) for group in groups]


def _covered_clusters(items: list[tuple[float, float, float]], min_coverage: float,
                      tolerance: float = 3.5) -> list[tuple[float, list[tuple[float, float]]]]:
    """Cluster parallel ruling strokes (including double-line borders) and keep axes with enough covered span."""
    groups: list[list[tuple[float, tuple[float, float]]]] = []
    for pos, start, end in sorted(items, key=lambda item: item[0]):
        if not groups or pos - groups[-1][-1][0] > tolerance:
            groups.append([(pos, (start, end))])
        else:
            groups[-1].append((pos, (start, end)))
    axes: list[tuple[float, list[tuple[float, float]]]] = []
    for group in groups:
        intervals = sorted(span for _, span in group)
        covered, cur_start, cur_end = 0.0, intervals[0][0], intervals[0][1]
        for nxt_start, nxt_end in intervals[1:]:
            if nxt_start <= cur_end + 2.0:
                cur_end = max(cur_end, nxt_end)
            else:
                covered += cur_end - cur_start
                cur_start, cur_end = nxt_start, nxt_end
        covered += cur_end - cur_start
        if covered >= min_coverage:
            axes.append((round(sum(pos for pos, _ in group) / len(group), 2), intervals))
    return axes


def _pdfium_ruled_components(rulings: list[list[float]], tolerance: float = 3.5) -> list[tuple[list[float], list[tuple[float, float, float, float]]]]:
    """Split page rulings into connected table components and reconstruct merged physical cell rectangles."""
    thin_h: list[tuple[str, float, float, float, float]] = []
    thin_v: list[tuple[str, float, float, float, float]] = []
    rects: list[tuple[float, float, float, float]] = []
    for l, t, r, b in rulings:
        w, h = r - l, b - t
        if w > 10.0 and h <= 2.5:
            y = (t + b) / 2
            thin_h.append(("h", l, y, r, y))
        elif h > 6.0 and w <= 2.5:
            x = (l + r) / 2
            thin_v.append(("v", x, t, x, b))
        elif w > 12.0 and h > 6.0:
            rects.append((l, t, r, b))
    segs = list(thin_h) + list(thin_v)
    if segs:
        # Group thin stroke segments first so inner cell-shading rectangles inside an already-stroked table are ignored.
        t_boxes = [(min(s[1], s[3]) - tolerance, min(s[2], s[4]) - tolerance,
                    max(s[1], s[3]) + tolerance, max(s[2], s[4]) + tolerance) for s in segs]
        t_parent = list(range(len(segs)))

        def t_find(i: int) -> int:
            while t_parent[i] != i:
                t_parent[i] = t_parent[t_parent[i]]
                i = t_parent[i]
            return i

        for i, bi in enumerate(t_boxes):
            for j in range(i + 1, len(t_boxes)):
                bj = t_boxes[j]
                if bi[0] <= bj[2] and bj[0] <= bi[2] and bi[1] <= bj[3] and bj[1] <= bi[3]:
                    ri, rj = t_find(i), t_find(j)
                    if ri != rj:
                        t_parent[ri] = rj
        stroked_regions: list[tuple[float, float, float, float]] = []
        by_root: dict[int, list[tuple[str, float, float, float, float]]] = defaultdict(list)
        for idx, seg in enumerate(segs):
            by_root[t_find(idx)].append(seg)
        for group in by_root.values():
            if sum(s[0] == "h" for s in group) >= 2 and sum(s[0] == "v" for s in group) >= 2:
                stroked_regions.append((min(min(s[1], s[3]) for s in group) - tolerance,
                                        min(min(s[2], s[4]) for s in group) - tolerance,
                                        max(max(s[1], s[3]) for s in group) + tolerance,
                                        max(max(s[2], s[4]) for s in group) + tolerance))
    else:
        stroked_regions = []
    for l, t, r, b in rects:
        if not any(rx0 <= r and l <= rx1 and ry0 <= b and t <= ry1 for rx0, ry0, rx1, ry1 in stroked_regions):
            segs.extend([("h", l, t, r, t), ("h", l, b, r, b), ("v", l, t, l, b), ("v", r, t, r, b)])
    if len(segs) < 4:
        return []
    boxes = [(min(s[1], s[3]) - tolerance, min(s[2], s[4]) - tolerance,
              max(s[1], s[3]) + tolerance, max(s[2], s[4]) + tolerance) for s in segs]
    parent = list(range(len(segs)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, bi in enumerate(boxes):
        for j in range(i + 1, len(boxes)):
            bj = boxes[j]
            if bi[0] <= bj[2] and bj[0] <= bi[2] and bi[1] <= bj[3] and bj[1] <= bi[3]:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[ri] = rj
    grouped: dict[int, list[tuple[str, float, float, float, float]]] = defaultdict(list)
    for idx, seg in enumerate(segs):
        grouped[find(idx)].append(seg)

    components: list[tuple[list[float], list[tuple[float, float, float, float]]]] = []
    for comp in grouped.values():
        hs = [(s[2], s[1], s[3]) for s in comp if s[0] == "h"]
        vs = [(s[1], s[2], s[4]) for s in comp if s[0] == "v"]
        if len(hs) < 2 or len(vs) < 2:
            continue
        x0 = min(min(s[1] for s in hs), min(s[0] for s in vs))
        x1 = max(max(s[2] for s in hs), max(s[0] for s in vs))
        y0 = min(min(s[0] for s in hs), min(s[1] for s in vs))
        y1 = max(max(s[0] for s in hs), max(s[2] for s in vs))
        width, height = max(x1 - x0, 1.0), max(y1 - y0, 1.0)
        xc = _covered_clusters(vs, min(height * 0.5, max(8.0, 0.2 * height)), tolerance)
        yc = _covered_clusters(hs, min(width * 0.5, max(15.0, 0.08 * width)), tolerance)
        if not (3 <= len(xc) <= 41 and 3 <= len(yc) <= 201):
            continue
        xs, ys = [pos for pos, _ in xc], [pos for pos, _ in yc]
        rows, cols = len(ys) - 1, len(xs) - 1

        def has_v(edge_idx: int, ya: float, yb: float) -> bool:
            need = 0.5 * (yb - ya)
            return sum(max(0.0, min(b, yb) - max(a, ya)) for a, b in xc[edge_idx][1]) >= need

        def has_h(edge_idx: int, xa: float, xb: float) -> bool:
            need = 0.5 * (xb - xa)
            return sum(max(0.0, min(b, xb) - max(a, xa)) for a, b in yc[edge_idx][1]) >= need

        used = [[False] * cols for _ in range(rows)]
        cell_rects: list[tuple[float, float, float, float]] = []
        for r in range(rows):
            for c in range(cols):
                if used[r][c]:
                    continue
                ce = c + 1
                while ce < cols and not used[r][ce] and not has_v(ce, ys[r], ys[r + 1]):
                    ce += 1
                re_ = r + 1
                while re_ < rows and all(not used[re_][k] and not has_h(re_, xs[k], xs[k + 1]) for k in range(c, ce)):
                    if (c > 0 and not has_v(c, ys[re_], ys[re_ + 1])) or (ce < cols and not has_v(ce, ys[re_], ys[re_ + 1])):
                        break
                    re_ += 1
                for rr in range(r, re_):
                    for cc in range(c, ce):
                        used[rr][cc] = True
                cell_rects.append((xs[c], ys[r], xs[ce], ys[re_]))
        components.append(([xs[0], ys[0], xs[-1], ys[-1]], cell_rects))
    return sorted(components, key=lambda item: (item[0][1], item[0][0]))


def pdfium_panels(pdf, number: int, allow_complex: bool, geometry_gate=None, *, allow_borderless: bool = False):
    """Fallback ruled and borderless table recovery using PDFium vector paths and glyphs (including rotated pages)."""
    from .aligned_grids import read_panels as read_aligned_panels
    from .numeric_cells import read_words
    from .ruled_geometry import cell_slots, materialize_panel
    from .text_layer import physical_box, source_page

    layer = source_page(pdf, number, upright=allow_complex, displayed_origin=True)
    if layer["rotation"] and not allow_complex:
        return
    words = [(w["text"], w["bbox"]) for w in layer["words"]]
    rulings = layer.get("rulings", ())
    found_ruled = False
    if rulings and words:
        for bbox_u, cell_rects in _pdfium_ruled_components(rulings):
            bbox_d = physical_box(bbox_u, layer)
            if geometry_gate is not None and not geometry_gate(bbox_d):
                continue
            shape = cell_slots(cell_rects)
            if shape is None:
                continue
            panel = materialize_panel(shape, bbox_u, lambda box: compact(read_words(words, box)))
            if panel is None:
                continue
            headers = panel["header_rows"]
            grid = panel["grid"]
            has_spans = headers > 1 or any(cell["row_span"] > 1 or cell["col_span"] > 1 for cell in panel["cells"])
            if has_spans and not allow_complex:
                continue
            if headers > 1 and any(NUMERIC.fullmatch(v) for row in grid[:headers] for v in row):
                continue
            labels = [" ".join(row[c] for row in grid[:headers] if row[c]) for c in range(len(grid[0]))]
            if (all(len(label.split()) <= 12 for label in labels)
                    and any(MEASUREMENT.fullmatch(v) for row in grid[headers:] for v in row)
                    and plausible_grid([labels, *grid[headers:]])):
                panel["bbox"] = bbox_d
                panel["cell_boxes"] = [[physical_box(b, layer) if b else None for b in row]
                                       for row in panel["cell_boxes"]]
                found_ruled = True
                if allow_complex and (layer.get("upright_for_pairing") or has_spans):
                    yield dict(panel, rule=complex_grids.RULE,
                               rotation=(layer.get("upright_turn", 0), layer["rotation"]))
                else:
                    yield panel
    if allow_borderless and not found_ruled and (layer.get("upright_for_pairing") or layer.get("rotation")):
        for panel in read_aligned_panels(words, words):
            bbox_d = physical_box(panel["bbox"], layer)
            if (0 <= bbox_d[0] < bbox_d[2] and 0 <= bbox_d[1] < bbox_d[3]
                    and (geometry_gate is None or geometry_gate(bbox_d, aligned=True))):
                panel["bbox"] = bbox_d
                panel["cell_boxes"] = [[physical_box(b, layer) if b else None for b in row]
                                       for row in panel["cell_boxes"]]
                if plausible_grid(panel["grid"]):
                    yield dict(panel, rule=complex_grids.RULE,
                               rotation=(layer.get("upright_turn", 0), layer["rotation"]),
                               structure="aligned_numeric_columns")


def repair_document(pdf, pages, chunks, tables, doc_id, max_chars, get_native, *, stacked_pages=(), allow_complex=False,
                    allow_borderless=False):
    try:
        import pymupdf
    except ImportError:
        pymupdf = None

    numbers = [p["page"] for p in pages if p.get("mode") in ("text", "hybrid") and (allow_complex or not p.get("rotation"))
               and not (p.get("orientation") or {}).get("normalized") and p["page"] not in stacked_pages]
    if not numbers:
        return chunks, tables, []
    claimed = defaultdict(list)
    for index, table in enumerate(tables):
        for region in table["regions"]:
            claimed[region["page"]].append((index, region["bbox"]))
    children = defaultdict(list)
    for chunk in chunks:
        if chunk["type"] == "table":
            children[chunk["table_id"]].append(chunk)
    additions, replacements, findings = defaultdict(list), {}, []

    def process_page(number: int, page, candidates_iter):
        try:
            candidates = list(candidates_iter())
        except (OSError, RuntimeError, ValueError) as error:
            findings.append({"page": number, "rule": RULE, "reason": "source_grid_unreadable",
                             "detail": f"{type(error).__name__}: {error}"})
            return
        pdfium_words = None
        for index, panel in enumerate(candidates, 1):
            try:
                owners = [(previous, box) for previous, box in claimed[number] if intersects(panel["bbox"], box)]
                if len(owners) > 1:
                    continue
                previous = None
                near = next((c for c in reversed(chunks) if c.get("page") == number and c["type"] == "text"), None)
                logical_id = f"{doc_id}#{RULE}-p{number}-{index}"
                template = {"doc_id": doc_id, "section": near["section"] if near else None,
                            "section_path": list(near.get("section_path", [])) if near else [],
                            "ocr": False, "quality": "ok"}
                caption = ""
                if owners:
                    (previous, box), = owners
                    original = tables[previous]
                    logical_id = original["table_id"]
                    context = replacement_for(box, panel, original, get_native, children[logical_id], number)
                    if context is None:
                        continue
                    template, caption = context
                if any(other is not panel and intersects(other["bbox"], panel["bbox"]) for other in candidates):
                    findings.append({"page": number, "rule": RULE, "reason": "competing_source_grids", "bbox": panel["bbox"]})
                    continue
                rule = panel.get("rule", RULE)
                if rule == RULE and page is not None:
                    if pdfium_words is None:
                        layer = source_page(pdf, number, displayed_origin=True)
                        pdfium_words = [(word["text"], word["bbox"]) for word in layer["words"]]
                    if not independently_proven(page, panel, pdfium_words):
                        findings.append({"page": number, "rule": RULE, "reason": "source_grid_readers_disagree", "bbox": panel["bbox"]})
                        continue
                ref = f"textlayer:{rule}:p{number}:{index}"
                table = grid_table_record(logical_id, doc_id, ref, number, panel["bbox"], panel["grid"])
                if rule == complex_grids.RULE:
                    table.update(cells=panel["cells"], header_rows=panel["header_rows"],
                                 rows_text=table_row_texts(panel["grid"], panel["header_rows"], table["num_cols"]))
                rendered = table_chunks(table, template, max_chars, caption)
                finding = {"page": number, "rule": rule, "action": "recovered", "bbox": panel["bbox"]}
                if rule == complex_grids.RULE:
                    finding["rotation"] = list(panel["rotation"])
                    if panel.get("structure"):
                        finding["structure"] = panel["structure"]
                if previous is None:
                    additions[number].extend(dict(c, _k1_added=True) for c in rendered)
                    tables.append(table)
                else:
                    finding.update(action="repartitioned", original_source_ref=tables[previous]["source_ref"])
                    replacements[logical_id] = rendered
                    tables[previous] = table
                findings.append(finding)
            except (OSError, RuntimeError, ValueError) as error:
                findings.append({"page": number, "rule": RULE, "reason": "source_grid_unreadable",
                                 "detail": f"{type(error).__name__}: {error}"})

    def make_gate(number: int):
        def could_use(box, *, aligned=False):
            owners = [(i, region) for i, region in claimed[number] if intersects(box, region)]
            if not owners:
                return True
            if len(owners) != 1:
                return False
            (index, region), = owners
            if not tables[index]["source_ref"].startswith("#/tables/"):
                return False
            return bbox_iou(box, region) >= .85 if aligned else all(
                abs(a - b) <= 5 for a, b in zip(box, region, strict=True))
        return could_use

    from .text_layer import cached_word_count

    if pymupdf is not None:
        with pymupdf.open(pdf) as document:
            for number in numbers:
                wcount = cached_word_count(pdf, number)
                if wcount is not None and wcount < 4:
                    continue
                page = document[number - 1]
                could_use = make_gate(number)
                process_page(
                    number,
                    page,
                    lambda page=page, could_use=could_use: (
                        table_panels(pdf, page, True, could_use, allow_borderless=allow_borderless)
                        if allow_complex else (ruled_grids(page) if not page.rotation else ())
                    ),
                )
    else:
        for number in numbers:
            could_use = make_gate(number)
            process_page(
                number,
                None,
                lambda number=number, could_use=could_use: pdfium_panels(
                    pdf, number, allow_complex, could_use, allow_borderless=allow_borderless
                ),
            )
    if not additions and not replacements:
        return chunks, tables, findings
    ordered, pending = [], iter(sorted(additions))
    current = next(pending, None)
    for chunk in chunks:
        while current is not None and current < min(chunk["pages"]):
            ordered.extend(additions[current])
            current = next(pending, None)
        if chunk["table_id"] in replacements:
            if children[chunk["table_id"]][0] is chunk:
                ordered.extend(replacements[chunk["table_id"]])
        else:
            ordered.append(chunk)
    if current is not None:
        ordered.extend(additions[current])
        for number in pending:
            ordered.extend(additions[number])
    return ordered, tables, findings
