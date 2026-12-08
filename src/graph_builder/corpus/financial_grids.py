"""Recover financial summaries with ruled rows and independently aligned columns."""
from __future__ import annotations

from itertools import pairwise
import re

from .casing_tables import RULE_TOLERANCE, assign_cell_words, read_cells, vertical_rules
from .ops_tables import chunk_template, grid_table_record, table_chunks
from .report_context import pdf_page_texts
from .ruled_panels import band_words
from .table_recognition import page_lines
from .text_layer import physical_box, source_page

RULE = "financial_summary"
FINANCIAL = re.compile(r"\b(?:AFE|costs?|financial|budget|expenditures?)\b", re.I)
AMOUNT = re.compile(r"[($+−-]?\s*\d[\d,]*(?:\.\d+)?\s*[%)]?")
KEY = re.compile(r"[A-Za-z0-9_.\-/]+")
TOTAL = re.compile(r"^(?:grand\s+)?totals?\b", re.I)


def bands(layer: dict) -> list[tuple[float, float, list[float]]]:
    """Group broad horizontal rules with the same bounds and merge adjacent duplicate strokes."""
    strokes = sorted((box[0], box[2], (box[1] + box[3]) / 2) for box in layer["rulings"]
                     if box[3] - box[1] <= RULE_TOLERANCE and box[2] - box[0] >= layer["width"] / 2)
    groups = []
    for left, right, y in strokes:
        match = next((item for item in groups if abs(item[0] - left) <= RULE_TOLERANCE
                      and abs(item[1] - right) <= RULE_TOLERANCE), None)
        if match is None:
            groups.append((left, right, [y]))
        else:
            match[2].append(y)
    result = []
    for left, right, positions in groups:
        ys = []
        for y in sorted(positions):
            if not ys or y - ys[-1] > RULE_TOLERANCE:
                ys.append(y)
        result.append((left, right, ys))
    return result


def financial_panels(layer: dict) -> list[dict]:
    lines = page_lines(layer)
    result = []
    for left, right, ys in bands(layer):
        for index in range(1, len(ys) - 2):
            top, header_end, first_end = ys[index - 1:index + 2]
            edges = vertical_rules(layer, header_end, first_end, left, right)
            if len(edges) < 5:
                continue
            title = [word["text"] for line in lines if top - 24 <= line["top"] < top
                     for word in line["words"] if left <= word["bbox"][0] and word["bbox"][2] <= right]
            head = assign_cell_words(band_words(lines, left, right, top, header_end), edges)
            header = read_cells(head) if head else []
            if not FINANCIAL.search(" ".join(title)) or not header or not all(header) or len(set(header)) != len(header):
                continue
            rows = []
            for upper, lower in pairwise(ys[index:]):
                # Totals often span the leading key/description columns, with body edges carried through.
                cells = assign_cell_words(band_words(lines, left, right, upper, lower), edges)
                if not cells:
                    break
                values = read_cells(cells)
                if len(values) < 4 or not all(AMOUNT.fullmatch(value) for value in values[2:]):
                    break
                name = " ".join(value for value in values[:2] if value)
                if TOTAL.match(name):
                    if rows:
                        rows.append([name, "", *values[2:]])
                        result.append({"grid": [header, *rows], "bbox": physical_box([left, top, right, lower], layer)})
                    break
                if not KEY.fullmatch(values[0]):
                    break
                rows.append(values)
    return result


def overlaps(a: list[float], b: list[float]) -> bool:
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def repair_document(pdf, pages, chunks, tables, doc_id, max_chars, *, stacked_pages=()):
    from .activity_detail import replace_chunks

    eligible = [page["page"] for page in pages if page["mode"] == "text" and page["page"] not in stacked_pages]
    if not chunks or not eligible:
        return chunks, tables, []
    pieces, additions = [], []
    for page, text in pdf_page_texts(pdf, eligible).items():
        if not FINANCIAL.search(text):
            continue
        layer = source_page(pdf, page, upright=True)
        for pos, panel in enumerate(financial_panels(layer), 1):
            if any(region["page"] == page and overlaps(panel["bbox"], region["bbox"])
                   for table in (*tables, *additions) for region in table["regions"]):
                continue
            ref = f"textlayer:{RULE}:p{page}:{pos}"
            table = grid_table_record(f"{doc_id}#{RULE}-p{page}-{pos}", doc_id, ref, page, panel["bbox"], panel["grid"])
            template = next((row for row in chunks if row["page"] == page), chunks[0])
            pieces.extend(table_chunks(table, dict(chunk_template(template), ocr=False, quality="ok"), max_chars))
            additions.append(table)
    return replace_chunks(chunks, pieces, set()), [*tables, *additions], []
