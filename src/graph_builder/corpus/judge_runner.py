"""Review extraction using source crops or deterministic PDFium comparisons."""
from __future__ import annotations

from base64 import b64encode
from collections import Counter
from dataclasses import dataclass
from io import BytesIO
import json
from pathlib import Path
import re
from threading import Lock
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .eval_gold import match_table, table_box
from .orientation import rotate_bbox
from .text_layer import source_page

VERDICTS = {"ok", "defective", "abstain"}
NUMBER = re.compile(r"(?<![\w.])[-+]?\d+(?:[,.:]\d+)*(?![\w.])")
PDFIUM_LOCK = Lock()


@dataclass(frozen=True)
class Evidence:
    case_id: str
    kind: str
    pdf: Path
    pages: tuple[int, ...]
    box: list[float] | None
    records: list[dict]


def case_evidence(case: dict, release, fid: str, pdf: Path, match_overlap: float) -> Evidence:
    pages = tuple(case["page_numbers"])
    box = case.get("bbox")
    kind = case["kind"]
    if kind in ("table_grid", "keyed_cells"):
        table, _ = match_table(release, fid, list(pages), box, match_overlap)
        records = [table] if table else []
    elif kind == "table_join":
        records = list({row["table_id"]: row for page in pages for row in release.tables_on[fid, page]}.values())
    elif kind == "form_kv":
        records = [row for page in pages for row in release.forms_on[fid, page]]
    else:
        records = list({row["chunk_id"]: row for page in pages for row in release.chunks_on[fid, page]}.values())
    return Evidence(case["case_id"], kind, pdf, pages, box, records)


def verdict(case_id: str, status: str, rationale: str) -> dict:
    if status not in VERDICTS or not isinstance(rationale, str) or not rationale.strip():
        raise ValueError("expected an ok, defective or abstain verdict with a nonempty rationale")
    return {"case_id": case_id, "verdict": status, "rationale": rationale.strip()}


def upright_box(box: list[float], layer: dict) -> list[float]:
    turn = layer["upright_turn"]
    width, height = layer["width"], layer["height"]
    if turn in (90, 270):
        width, height = height, width
    return rotate_bbox(box, width, height, turn)


def inside_words(layer: dict, box: list[float]) -> list[dict]:
    left, top, right, bottom = upright_box(box, layer)
    return [word for word in layer["words"] if left <= (word["bbox"][0] + word["bbox"][2]) / 2 <= right
            and top <= (word["bbox"][1] + word["bbox"][3]) / 2 <= bottom]


def number_tokens(text: str) -> Counter:
    return Counter(token.replace(",", "") for token in NUMBER.findall(text))


def table_checks(record: dict, page: int, layer: dict) -> str | None:
    box = table_box(record, page)
    if not box:
        return None
    words = inside_words(layer, box)
    observed = number_tokens(" ".join(word["text"] for word in words))
    parts = [part for part in record.get("parts", []) if part["page"] == page]
    grid = record["grid"]
    if parts and parts[0].get("row_start") is not None and len(record.get("pages", [])) > 1:
        part = parts[0]
        lo, hi = part["row_start"], part["row_end"]
        visible = part.get("cell_sources")
        extracted = (" ".join(cell["text"] for cell in visible) if visible else
                     " ".join(cell for row in grid[lo:hi] for cell in row))
        if lo and part.get("header"):
            extracted += " " + " ".join(cell for row in part["header"] for cell in row)
        rows = grid[lo:hi]
    else:
        extracted = " ".join(cell for row in grid for cell in row)
        rows = grid
    if not observed:
        return None
    missing = observed - number_tokens(extracted)
    if missing:
        return f"Page {page} has {sum(missing.values())} visible numeric token(s) absent from the extraction."
    numeric_bands = Counter(word["row"] for word in words if number_tokens(word["text"]))
    if sum(count >= 3 for count in numeric_bands.values()) > len(rows):
        return f"Page {page} has more aligned numeric bands than extracted rows."
    return ""


def form_checks(record: dict, layer: dict) -> str | None:
    supported = False
    for field in record["fields"]:
        for name in ("key", "value"):
            value, box = field.get(name), field.get(f"{name}_bbox")
            if not value or not box:
                continue
            source = " ".join(word["text"] for word in inside_words(layer, box))
            want, got = (Counter(re.findall(r"\w+", text.casefold())) for text in (value, source))
            if got and want - got:
                return f"Page {record['page']} has a form {name} that disagrees with its source box."
            supported |= bool(want and got)
    return "" if supported else None


def cross_reader(evidence: Evidence) -> dict:
    ident = evidence.case_id
    if evidence.kind in ("table_grid", "keyed_cells", "form_kv") and not evidence.records:
        layers = [source_page(evidence.pdf, page, upright=True) for page in evidence.pages]
        words = [word for layer in layers for word in
                 (inside_words(layer, evidence.box) if evidence.box else layer["words"])]
        numbers = sum(number_tokens(" ".join(word["text"] for word in words)).values())
        if numbers >= 3:
            return verdict(ident, "defective", "Printed numeric evidence is visible and the requested record is missing.")
        return verdict(ident, "abstain", "The requested record is missing and source evidence is insufficient.")
    if evidence.kind not in ("table_grid", "keyed_cells", "form_kv"):
        return verdict(ident, "abstain", "Numeric and form checks do not establish the expected reading order or seam.")
    supported = False
    for page in evidence.pages:
        layer = source_page(evidence.pdf, page, upright=True)
        for record in evidence.records:
            if evidence.kind == "form_kv" and record["page"] != page:
                continue
            reason = (form_checks(record, layer) if evidence.kind == "form_kv" else
                      table_checks(record, page, layer))
            if reason:
                return verdict(ident, "defective", reason)
            supported |= reason is not None
    return verdict(ident, "ok" if supported else "abstain",
                   "The checked numeric bands or form regions agree with the source." if supported else
                   "The source region has insufficient comparable text.")


def page_png(document, number: int, layer: dict, bbox: list[float] | None,
             dpi: float, margin: float) -> str:
    page = document[number - 1]
    try:
        turn = layer["upright_turn"]
        width, height = layer["width"], layer["height"]
        left, top, right, bottom = upright_box(bbox, layer) if bbox else (0, 0, width, height)
        crop = (max(0, left - margin), max(0, height - bottom - margin),
                max(0, width - right - margin), max(0, top - margin))
        bitmap = page.render(scale=dpi / 72, rotation=turn, crop=crop)
        try:
            buffer = BytesIO()
            bitmap.to_pil().convert("RGB").save(buffer, format="PNG")
        finally:
            bitmap.close()
    finally:
        page.close()
    return "data:image/png;base64," + b64encode(buffer.getvalue()).decode("ascii")


def messages(evidence: Evidence, prompt: dict) -> list[dict]:
    import pypdfium2

    keys = ("grid", "header_rows", "pages", "page", "fields", "text", "join")
    extract = [{key: row[key] for key in keys if key in row} for row in evidence.records]
    content = [{"type": "text", "text": json.dumps({"kind": evidence.kind, "extraction": extract}, ensure_ascii=False)}]
    with pypdfium2.PdfDocument(evidence.pdf) as document:
        for index, number in enumerate(evidence.pages):
            layer = source_page(evidence.pdf, number, upright=True)
            boxes = [box for record in evidence.records if (box := table_box(record, number))]
            box = evidence.box if index == 0 and evidence.box else None
            if box is None and boxes:
                box = [min(b[0] for b in boxes), min(b[1] for b in boxes),
                       max(b[2] for b in boxes), max(b[3] for b in boxes)]
            url = page_png(document, number, layer, box, prompt["render_dpi"], prompt["crop_margin_pt"])
            content.extend([{"type": "text", "text": f"PDF page {number}"},
                            {"type": "image_url", "image_url": {"url": url}}])
    return [{"role": "system", "content": prompt["system"]}, {"role": "user", "content": content}]


def endpoint(base_url: str) -> str:
    base_url = base_url.rstrip("/")
    parsed = urlsplit(base_url)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
            or parsed.query or parsed.fragment):
        raise ValueError("base URL must be an HTTP(S) URL without credentials, query or fragment")
    if base_url.endswith("/chat/completions"):
        return base_url
    return base_url + ("/chat/completions" if base_url.endswith("/v1") else "/v1/chat/completions")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def openai_vlm(evidence: Evidence, prompt: dict, *, url: str, model: str, api_key: str | None,
               timeout: float, max_retries: int) -> dict:
    with PDFIUM_LOCK:
        evidence_messages = messages(evidence, prompt)
    payload = {"model": model, "messages": evidence_messages, "temperature": 0,
               "response_format": {"type": "json_object"}}
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = Request(url, json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    opener = build_opener(NoRedirect())
    for attempt in range(max_retries + 1):
        delay = min(8, 0.25 * 2 ** attempt)
        try:
            with opener.open(request, timeout=timeout) as response:
                envelope = json.load(response)
                answer = json.loads(envelope["choices"][0]["message"]["content"])
                return verdict(evidence.case_id, answer["verdict"], answer["rationale"])
        except HTTPError as error:
            status = error.code
            retry = error.headers.get("Retry-After", "")
            error.close()
            if status not in (408, 429) and not 500 <= status < 600:
                raise RuntimeError(f"endpoint returned HTTP {status} for {evidence.case_id}") from None
            if retry.isdecimal():
                delay = min(60, int(retry))
            failure = f"HTTP {status}"
        except (URLError, TimeoutError, ValueError, TypeError, KeyError, IndexError) as error:
            failure = type(error).__name__
        if attempt < max_retries:
            sleep(delay)
    raise RuntimeError(f"judge failed for {evidence.case_id} after {max_retries + 1} attempts ({failure})")
