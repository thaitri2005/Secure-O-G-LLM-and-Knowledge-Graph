"""Direct PDFium glyphs and vector rulings, independent of conversion output."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import ctypes
from pathlib import Path
from typing import Iterator

_ACTIVE_PDF_CACHE: ContextVar[dict | None] = ContextVar("k1_active_pdf_cache", default=None)


def _norm_pdf_key(path: Path | bytes) -> str | None:
    if isinstance(path, Path):
        try:
            return str(path.resolve()).lower()
        except OSError:
            return str(path).lower()
    return None


@contextmanager
def source_document_cache(path: Path) -> Iterator[None]:
    """Keep a single open PDFium handle and page-layer cache for one PDF document."""
    import pypdfium2 as pdfium

    key = _norm_pdf_key(path)
    current = _ACTIVE_PDF_CACHE.get()
    if current is not None and current["key"] == key:
        yield
        return
    doc = pdfium.PdfDocument(path)
    state = {"key": key, "doc": doc, "layers": {}, "raw_texts": {}}
    token = _ACTIVE_PDF_CACHE.set(state)
    try:
        yield
    finally:
        _ACTIVE_PDF_CACHE.reset(token)
        doc.close()


@contextmanager
def open_pdfium(path: Path | bytes):
    """Yield the cached open PdfDocument when ``path`` matches the active cache, else open temporarily."""
    import pypdfium2 as pdfium

    current = _ACTIVE_PDF_CACHE.get()
    key = _norm_pdf_key(path)
    if current is not None and key is not None and current["key"] == key:
        yield current["doc"]
        return
    with pdfium.PdfDocument(path) as doc:
        yield doc


def cached_raw_text(path: Path, number: int) -> str | None:
    """Return cached raw textpage text for ``number`` when available in the active document cache."""
    current = _ACTIVE_PDF_CACHE.get()
    key = _norm_pdf_key(path)
    if current is not None and key is not None and current["key"] == key:
        return current["raw_texts"].get(number)
    return None


def record_raw_text(path: Path, number: int, text: str) -> None:
    """Store raw textpage text in the active document cache if matching ``path``."""
    current = _ACTIVE_PDF_CACHE.get()
    key = _norm_pdf_key(path)
    if current is not None and key is not None and current["key"] == key:
        current["raw_texts"][number] = text


def cached_word_count(path: Path, number: int) -> int | None:
    """Return cached visible word count for ``number`` if any frame of that page was already scanned."""
    current = _ACTIVE_PDF_CACHE.get()
    key = _norm_pdf_key(path)
    if current is None or key is None or current["key"] != key:
        return None
    for (pno, _, disp, ovr), layer in current["layers"].items():
        if pno == number and ovr is None and not disp:
            return len(layer["words"])
    for (pno, _, _, _), layer in current["layers"].items():
        if pno == number:
            return len(layer["words"])
    return None


def union(items: list) -> list | None:
    """Return the enclosing box of source glyphs or rectangles."""
    boxes = [item["bbox"] if isinstance(item, dict) else item for item in items]
    return [min((b[0] for b in boxes)), min((b[1] for b in boxes)), max((b[2] for b in boxes)), max((b[3] for b in boxes))] if boxes else None

def _upright_turn(textpage, rotation: int) -> int:
    """Clockwise turn (0, 90, 180, 270) that puts displayed page coordinates into an upright reading frame."""
    from .orientation import DEFAULT_SETTINGS, classify, measure_steps

    steps = measure_steps(textpage, DEFAULT_SETTINGS)
    verdict = classify(rotation, steps, DEFAULT_SETTINGS)
    if verdict["state"] == "sideways":
        return (-verdict["displayed"]) % 360
    if verdict["state"] in ("no_text", "no_text_rotated") and rotation in (90, 180, 270):
        return (-rotation) % 360
    return 0


def source_page(path: Path | bytes, number: int, upright: bool=False, *, displayed_origin: bool=False,
                rotation_override: int | None = None) -> dict:
    """Read visible glyphs and vector paths, optionally in the normalized copy's or upright reading frame."""
    from pypdfium2 import raw
    from .orientation import rotate_bbox

    current = _ACTIVE_PDF_CACHE.get()
    doc_key = _norm_pdf_key(path)
    use_cache = current is not None and doc_key is not None and current["key"] == doc_key
    if use_cache:
        cache_key = (number, bool(upright), bool(displayed_origin), rotation_override)
        if cache_key in current["layers"]:
            return dict(current["layers"][cache_key])

    with open_pdfium(path) as pdf:
        page = pdf[number - 1]
        try:
            textpage = page.get_textpage()
            try:
                width, height = page.get_size()
                native_rotation = page.get_rotation()
                rotation = native_rotation
                eff_override = None if rotation_override == native_rotation else rotation_override
                if use_cache and eff_override != rotation_override:
                    alt_key = (number, bool(upright), bool(displayed_origin), eff_override)
                    if alt_key in current["layers"]:
                        return dict(current["layers"][alt_key])
                rw, rh = (height, width) if rotation in (90, 270) else (width, height)
                if eff_override is not None:
                    rotation = eff_override
                    width, height = (rh, rw) if rotation in (90, 270) else (rw, rh)
                upright_turn = _upright_turn(textpage, rotation) if upright else 0
                if use_cache and upright and upright_turn == 0:
                    plain_key = (number, False, bool(displayed_origin), eff_override)
                    if plain_key in current["layers"]:
                        hit = current["layers"][plain_key]
                        current["layers"][(number, True, bool(displayed_origin), eff_override)] = hit
                        return dict(hit)
                if upright_turn in (90, 270):
                    view_width, view_height = height, width
                else:
                    view_width, view_height = width, height
                origin_x, origin_y = page.get_bbox()[:2] if displayed_origin else (0, 0)
                if use_cache and displayed_origin and origin_x == 0 and origin_y == 0:
                    base_key = (number, bool(upright) if upright_turn else False, False, eff_override)
                    if base_key in current["layers"]:
                        base_layer = current["layers"][base_key]
                        if all(0 <= (c["bbox"][0] + c["bbox"][2]) / 2 <= view_width
                               and 0 <= (c["bbox"][1] + c["bbox"][3]) / 2 <= view_height
                               for c in base_layer["chars"]):
                            current["layers"][(number, bool(upright), True, eff_override)] = base_layer
                            if not upright_turn:
                                current["layers"][(number, False, True, eff_override)] = base_layer
                                current["layers"][(number, True, True, eff_override)] = base_layer
                            return dict(base_layer)

                def frame(box):
                    l, b, r, t = box
                    l, b, r, t = l - origin_x, b - origin_y, r - origin_x, t - origin_y
                    physical = {0: [l, rh - t, r, rh - b], 90: [b, l, t, r], 180: [rw - r, b, rw - l, t], 270: [rh - t, rw - r, rh - b, rw - l]}[rotation]
                    if upright_turn:
                        return rotate_bbox(physical, width, height, upright_turn)
                    return physical
                chars = []
                clips = {}
                n_chars = textpage.count_chars()
                raw_text = textpage.get_text_range()
                fast_text = raw_text if len(raw_text) == n_chars else None
                for i in range(n_chars):
                    value = fast_text[i] if fast_text is not None else textpage.get_text_range(i, 1)
                    if not value.strip():
                        continue
                    bb = frame(textpage.get_charbox(i, loose=True))
                    if bb[2] - bb[0] < 0.05 or bb[3] - bb[1] < 0.5:
                        continue
                    obj = textpage.get_textobj(i)
                    pointer = ctypes.cast(obj.raw, ctypes.c_void_p).value if obj else None
                    if pointer not in clips:
                        boxes = []
                        clip = raw.FPDFPageObj_GetClipPath(obj) if obj else None
                        for path_index in range(max(0, raw.FPDFClipPath_CountPaths(clip))) if clip else []:
                            points = []
                            for segment_index in range(raw.FPDFClipPath_CountPathSegments(clip, path_index)):
                                segment = raw.FPDFClipPath_GetPathSegment(clip, path_index, segment_index)
                                x = ctypes.c_float()
                                y = ctypes.c_float()
                                if raw.FPDFPathSegment_GetPoint(segment, x, y):
                                    points.append((x.value, y.value))
                            if points:
                                boxes.append(frame([min((p[0] for p in points)), min((p[1] for p in points)), max((p[0] for p in points)), max((p[1] for p in points))]))
                        clips[pointer] = boxes
                    cx, cy = ((bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2)
                    if displayed_origin and not (0 <= cx <= view_width and 0 <= cy <= view_height):
                        continue
                    if any((not (clip[0] - 0.1 <= cx <= clip[2] + 0.1 and clip[1] - 0.1 <= cy <= clip[3] + 0.1) for clip in clips[pointer])):
                        continue
                    chars.append({"text": value, "bbox": bb, "index": i})
                rulings = []
                ruling_errors = 0
                for obj in page.get_objects():
                    if obj.type != raw.FPDF_PAGEOBJ_PATH:
                        continue
                    try:
                        bb = frame(obj.get_bounds())
                    except (RuntimeError, ValueError, ctypes.ArgumentError):
                        ruling_errors += 1
                        continue
                    if bb[2] - bb[0] > 0.5 or bb[3] - bb[1] > 0.5:
                        rulings.append(bb)
                rows = []
                for char in sorted(chars, key=lambda c: ((c["bbox"][1] + c["bbox"][3]) / 2, c["bbox"][0])):
                    cy = (char["bbox"][1] + char["bbox"][3]) / 2
                    if not rows or abs(cy - rows[-1]["cy"]) > 2.2:
                        rows.append({"cy": cy, "chars": []})
                    rows[-1]["chars"].append(char)
                words = []
                for row_id, row in enumerate(rows):
                    run = []
                    last = None
                    for char in sorted(row["chars"], key=lambda c: c["bbox"][0]):
                        gap = char["bbox"][0] - last["bbox"][2] if last else 0
                        if last:
                            s_idx, e_idx = last["index"] + 1, char["index"]
                            whitespace = (any(ch.isspace() for ch in fast_text[s_idx:e_idx]) if fast_text is not None
                                          else any(textpage.get_text_range(j, 1).isspace() for j in range(s_idx, e_idx)))
                        else:
                            whitespace = False
                        colon_boundary = last and last["text"] == ":" and any((c["text"].isalpha() for c in run))
                        if last and (whitespace or colon_boundary or gap > max(2, 0.65 * (char["bbox"][3] - char["bbox"][1]))):
                            words.append({"text": "".join((c["text"] for c in run)), "bbox": union(run), "row": row_id})
                            run = []
                        run.append(char)
                        last = char
                    if run:
                        words.append({"text": "".join((c["text"] for c in run)), "bbox": union(run), "row": row_id})
                result = {"page": number, "width": view_width, "height": view_height, "rotation": rotation,
                          "upright_for_pairing": bool(upright_turn), "upright_turn": upright_turn,
                          "chars": chars, "words": words, "rulings": rulings, "text": raw_text,
                          "provenance": "Direct PDFium glyphs and vector paths only."}
                if ruling_errors:
                    result["ruling_errors"] = ruling_errors
                if use_cache:
                    current["raw_texts"][number] = raw_text
                    current["layers"][(number, bool(upright), bool(displayed_origin), eff_override)] = result
                    if rotation_override != eff_override:
                        current["layers"][(number, bool(upright), bool(displayed_origin), rotation_override)] = result
                    if upright and upright_turn == 0:
                        current["layers"][(number, False, bool(displayed_origin), eff_override)] = result
                return dict(result)
            finally:
                textpage.close()
        finally:
            page.close()


def physical_box(bb: list | None, layer: dict) -> list | None:
    """Map an upright pairing box back to the displayed physical page."""
    if bb and layer.get("upright_for_pairing"):
        from .orientation import rotate_bbox

        turn = layer.get("upright_turn", 90)
        return rotate_bbox(bb, layer["width"], layer["height"], (-turn) % 360)
    return bb
