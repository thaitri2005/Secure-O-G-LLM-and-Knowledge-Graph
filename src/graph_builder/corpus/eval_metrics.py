"""Pure metric functions of the Track A evaluation framework (WS1, design 2.4).

Every function is deterministic and side-effect free. Rates are ``fractions.Fraction`` internally and are rounded only
when a report is written. An undefined value is ``None`` together with a machine-readable ``reason``, never ``0`` or
``nan``. Only the standard library is used; nothing here imports ``graph_builder.corpus``.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import math
import re
import unicodedata
from typing import Any, Iterable

DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"), "-")
TOKEN = re.compile(r"[0-9A-Za-zÀ-ỹ]+(?:[.,][0-9]+)*")
QUALIFIERS = ("<", ">", "~", "≈")
NUMERIC_OUTCOMES = ("pred_not_numeric", "value_mismatch", "qualifier_mismatch", "unit_mismatch", "precision_mismatch",
                    "exact")
DEFAULT_CONFIG = {
    "number_locale": "en",
    "currency_symbols": ["US$", "$", "VND", "đ"],
    "unit_aliases": {"ft": ["ft"], "m": ["m"], "in": ["in", "ins", "\""], "ppg": ["ppg"], "%": ["%"],
                     "bbl": ["bbl", "bbls"], "hr": ["hr", "hrs"], "psi": ["psi"], "deg": ["deg", "°"],
                     "degF": ["°F", "degF"], "degC": ["°C", "degC"]},
    "mask_values": ["^-{2,}$", "(?i)^n/?a$", "^\\*+$"],
}


# --------------------------------------------------------------------------------------------------- normalisation
def norm_text(value: Any) -> str:
    """NFC, Unicode dashes and minus to ``-``, every Unicode space to a space, whitespace collapsed, stripped."""
    text = unicodedata.normalize("NFC", "" if value is None else str(value)).translate(DASHES)
    text = "".join(" " if ch.isspace() or unicodedata.category(ch) == "Zs" else ch for ch in text)
    return " ".join(text.split())


def norm_loose(value: Any) -> str:
    """``norm_text``, casefold, one trailing colon dropped, no space before ``, . ; :``."""
    text = norm_text(value).casefold()
    if text.endswith(":"):
        text = text[:-1].rstrip()
    return re.sub(r"\s+([,.;:])", r"\1", text)


def tokens(value: Any) -> list[str]:
    return TOKEN.findall(norm_loose(value))


def rate(numerator: int, denominator: int, reason: str = "no_items") -> dict:
    """``{"numerator", "denominator", "value", "reason"}``; ``value`` is a Fraction, or None when the denominator is 0."""
    if denominator == 0:
        return {"numerator": numerator, "denominator": 0, "value": None, "reason": reason}
    return {"numerator": numerator, "denominator": denominator, "value": Fraction(numerator, denominator), "reason": None}


def f1(precision: Fraction | None, recall: Fraction | None, reason: str = "no_matches") -> dict:
    if precision is None or recall is None or precision + recall == 0:
        return {"value": None, "reason": reason if precision is not None and recall is not None else "undefined_component"}
    return {"value": 2 * precision * recall / (precision + recall), "reason": None}


# --------------------------------------------------------------------------------------------------------- numbers
@dataclass(frozen=True)
class NumberValue:
    value: Decimal
    decimals: int
    unit: str | None = None
    qualifier: str | None = None
    currency: str | None = None


def _unit_map(cfg: dict) -> dict[str, str]:
    mapping = {}
    for canonical, aliases in sorted(cfg.get("unit_aliases", {}).items()):
        mapping[canonical] = canonical
        for alias in aliases:
            mapping[alias] = canonical
    return mapping


def _number_pattern(cfg: dict) -> re.Pattern:
    locale = cfg.get("number_locale", "en")
    if locale == "en":
        digits = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+"
    elif locale == "vi":
        digits = r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?|,\d+"
    else:
        raise ValueError(f"unknown number_locale: {locale!r}")
    currencies = "|".join(re.escape(c) for c in sorted(cfg.get("currency_symbols", []), key=lambda c: (-len(c), c)))
    units = "|".join(re.escape(u) for u in sorted(_unit_map(cfg), key=lambda u: (-len(u), u)))
    currency = rf"(?P<cur>{currencies})?" if currencies else r"(?P<cur>(?!))?"
    unit = rf"(?:\s?(?P<unit>{units}))?" if units else r"(?P<unit>(?!))?"
    return re.compile(
        r"^(?P<q>[<>~≈])?\s?(?P<s1>[-+])?\s?" + currency + r"\s?(?P<s2>[-+])?"
        r"(?:\((?P<pnum>" + digits + r")\)|(?P<num>" + digits + r"))"
        r"(?P<mag>[KM])?" + unit + r"$")


_PATTERNS: dict[str, re.Pattern] = {}


def parse_number(value: Any, cfg: dict | None = None) -> NumberValue | None:
    """Parse a whole cell as a number (design 2.4.2); anything else returns None and is scored as text."""
    cfg = cfg or DEFAULT_CONFIG
    text = norm_text(value)
    if not text:
        return None
    key = repr((cfg.get("number_locale", "en"), cfg.get("currency_symbols"), sorted(_unit_map(cfg).items())))
    pattern = _PATTERNS.get(key)
    if pattern is None:
        pattern = _PATTERNS[key] = _number_pattern(cfg)
    match = pattern.match(text)
    if not match:
        return None
    if match["s1"] and match["s2"]:
        return None
    digits = match["num"] if match["num"] is not None else match["pnum"]
    if cfg.get("number_locale", "en") == "en":
        plain = digits.replace(",", "")
        fraction = digits.split(".", 1)[1] if "." in digits else ""
    else:
        plain = digits.replace(".", "").replace(",", ".")
        fraction = digits.split(",", 1)[1] if "," in digits else ""
    if plain.startswith("."):
        plain = "0" + plain
    try:
        number = Decimal(plain)
    except InvalidOperation:  # pragma: no cover - the pattern only admits digits
        return None
    decimals = len(fraction)
    if match["mag"]:
        if not match["cur"]:
            return None  # K/M only directly after a currency amount
        number *= 1000 if match["mag"] == "K" else 1000000
        decimals = 0
    sign = match["s1"] or match["s2"]
    if sign == "-" or match["pnum"] is not None:
        number = -number
    unit = _unit_map(cfg).get(match["unit"]) if match["unit"] else None
    return NumberValue(number, decimals, unit, match["q"], match["cur"])


def compare_number(gold: NumberValue, pred: NumberValue | None) -> str:
    """First matching outcome of design 2.4.3; ``0.0 -> 8.0`` is ``value_mismatch``."""
    if pred is None:
        return "pred_not_numeric"
    if gold.value != pred.value:
        return "value_mismatch"
    if gold.qualifier != pred.qualifier:
        return "qualifier_mismatch"
    if (gold.unit is not None and pred.unit != gold.unit) or (gold.unit is None and pred.unit is not None):
        return "unit_mismatch"
    if gold.decimals != pred.decimals:
        return "precision_mismatch"
    return "exact"


def is_mask(value: Any, cfg: dict | None = None) -> bool:
    cfg = cfg or DEFAULT_CONFIG
    text = norm_text(value)
    return bool(text) and any(re.search(pattern, text) for pattern in cfg.get("mask_values", []))


def compare_cell(gold: Any, pred: Any, cfg: dict | None = None, masked: bool = False) -> tuple[str, bool]:
    """(outcome, numeric): numbers by ``compare_number``, masks by ``is_mask``, other text by ``norm_text`` equality."""
    cfg = cfg or DEFAULT_CONFIG
    if masked:
        return ("masked_ok" if is_mask(pred, cfg) else "mask_lost"), False
    number = parse_number(gold, cfg)
    if number is not None:
        return compare_number(number, parse_number(pred, cfg)), True
    return ("exact" if norm_text(gold) == norm_text(pred) else "text_mismatch"), False


# ---------------------------------------------------------------------------------------------------------- tables
def column_labels(grid: list[list[Any]], header_rows: int, width: int) -> list[str]:
    labels = []
    for j in range(width):
        parts = [norm_loose(row[j]) for row in grid[:header_rows] if j < len(row) and norm_loose(row[j])]
        labels.append(" ".join(parts))
    return labels


def _width(grid: list[list[Any]]) -> int:
    return max((len(row) for row in grid), default=0)


def record_drop_rate(gold_rows: list[list[Any]], pred_rows: list[list[Any]]) -> dict:
    """Gold body rows without a pred row whose first non-empty cell equals theirs (``norm_loose``, each pred row used
    once) over gold body rows; all-empty gold rows are not counted."""
    def first(row):
        return next((norm_loose(cell) for cell in row if norm_loose(cell)), None)
    available = Counter(key for key in (first(row) for row in pred_rows) if key is not None)
    dropped, total, missing = 0, 0, []
    for index, row in enumerate(gold_rows):
        key = first(row)
        if key is None:
            continue
        total += 1
        if available[key] > 0:
            available[key] -= 1
        else:
            dropped += 1
            missing.append(index)
    result = rate(dropped, total, "no_gold_rows")
    result["dropped_rows"] = missing
    return result


def table_scores(gold: dict, pred: dict | None, cfg: dict | None = None) -> dict:
    """Dimension, header alignment, positional body cells, numeric outcomes, cell token F1 and record drops."""
    cfg = cfg or DEFAULT_CONFIG
    grid, header_rows = gold["grid"], gold["header_rows"]
    gold_width = gold.get("num_cols", _width(grid))
    body = grid[header_rows:]
    if pred is None:
        pred_grid, pred_header_rows = [], 0
    else:
        pred_grid, pred_header_rows = pred.get("grid") or [], pred.get("header_rows") or 0
    pred_width = _width(pred_grid)
    pred_body = pred_grid[pred_header_rows:]
    result: dict[str, Any] = {"found": pred is not None}
    result["dimension"] = {"gold": [gold.get("num_rows", len(grid)), gold_width], "pred": [len(pred_grid), pred_width],
                           "exact": pred is not None and len(pred_grid) == gold.get("num_rows", len(grid))
                           and pred_width == gold_width}
    if header_rows == 0:
        result["header_alignment"] = {"numerator": 0, "denominator": 0, "value": None, "reason": "no_gold_header"}
    else:
        gold_labels = column_labels(grid, header_rows, gold_width)
        pred_labels = column_labels(pred_grid, pred_header_rows, pred_width)
        equal = sum(1 for j, label in enumerate(gold_labels) if j < len(pred_labels) and pred_labels[j] == label)
        result["header_alignment"] = rate(equal, len(gold_labels), "no_gold_columns")
    outcomes: Counter = Counter()
    non_exact, body_exact, body_cells = [], 0, 0
    overlap = gold_tokens = 0
    for i, row in enumerate(body):
        for j in range(gold_width):
            gold_cell = row[j] if j < len(row) else ""
            inside = i < len(pred_body) and j < len(pred_body[i])
            pred_cell = pred_body[i][j] if inside else None
            gold_tok = Counter(tokens(gold_cell))
            gold_tokens += sum(gold_tok.values())
            if inside:
                overlap += sum((gold_tok & Counter(tokens(pred_cell))).values())
            body_cells += 1
            number = parse_number(gold_cell, cfg)
            if number is not None:
                outcome = compare_number(number, parse_number(pred_cell, cfg)) if inside else "missing"
                outcomes[outcome] += 1
                if outcome != "exact":
                    non_exact.append({"row": header_rows + i, "col": j, "gold": gold_cell,
                                      "pred": pred_cell, "outcome": outcome})
            if inside and norm_text(gold_cell) == norm_text(pred_cell):
                body_exact += 1
    pred_tokens = sum(len(tokens(cell)) for row in pred_body for cell in row)
    numeric_total = sum(outcomes.values())
    result["numeric"] = {"outcomes": dict(sorted(outcomes.items())), "exact": rate(outcomes["exact"], numeric_total,
                                                                                    "no_numeric_cells"),
                         "value_equal": rate(outcomes["exact"] + outcomes["precision_mismatch"], numeric_total,
                                             "no_numeric_cells"),
                         "non_exact": non_exact}
    result["body_cells_exact"] = rate(body_exact, body_cells, "no_body_cells")
    result["cell_token_f1"] = token_f1(overlap, gold_tokens, pred_tokens)
    result["record_drop"] = record_drop_rate(body, pred_body)
    return result


def token_f1(overlap: int, gold_tokens: int, pred_tokens: int) -> dict:
    """Micro multiset token F1 from counts; both sides empty -> ``None``, ``no_tokens``."""
    if gold_tokens == 0 and pred_tokens == 0:
        return {"overlap": 0, "gold_tokens": 0, "pred_tokens": 0, "value": None, "reason": "no_tokens"}
    precision = Fraction(overlap, pred_tokens) if pred_tokens else Fraction(0)
    recall = Fraction(overlap, gold_tokens) if gold_tokens else Fraction(0)
    value = 2 * precision * recall / (precision + recall) if precision + recall else Fraction(0)
    return {"overlap": overlap, "gold_tokens": gold_tokens, "pred_tokens": pred_tokens, "value": value, "reason": None}


def restrict_rows(table: dict, pages: list[int]) -> tuple[list[list[Any]], list[int]]:
    """Header rows ``[0, header_rows)`` plus, for each part on a gold page, body rows ``[max(row_start, header_rows),
    row_end)`` (half-open; design 2.5 step 2). The header is counted once. Returns (grid, part pages used)."""
    header_rows = table.get("header_rows") or 0
    grid = table.get("grid") or []
    rows, used, seen = [list(row) for row in grid[:header_rows]], [], set()
    for part in table.get("parts") or []:
        if part.get("page") not in pages:
            continue
        used.append(part["page"])
        for index in range(max(part.get("row_start", 0), header_rows), part.get("row_end", len(grid))):
            if index < len(grid) and index not in seen:
                seen.add(index)
                rows.append(list(grid[index]))
    return rows, used


# ----------------------------------------------------------------------------------------------------------- forms
def _occurrences(keys: list[str]) -> list[tuple[str, int]]:
    seen: Counter = Counter()
    result = []
    for key in keys:
        result.append((key, seen[key]))
        seen[key] += 1
    return result


def kv_scores(gold_pairs: list[dict], pred_fields: list[dict], complete: bool, cfg: dict | None = None) -> dict:
    """Key-value exact and normalised scores matched by ``(norm_loose(key), occurrence index)`` (design 2.4.5)."""
    cfg = cfg or DEFAULT_CONFIG
    gold_keys = _occurrences([norm_loose(p["key"]) for p in gold_pairs])
    pred_keys = _occurrences([norm_loose(f.get("key")) for f in pred_fields])
    pred_by = {key: field for key, field in zip(pred_keys, pred_fields)}
    gold_names = {key for key, _ in gold_keys}
    exact = normalised = 0
    outcomes: Counter = Counter()
    rows = []
    for (key, index), pair in zip(gold_keys, gold_pairs):
        field = pred_by.get((key, index))
        gold_value = pair.get("value", "")
        if field is None:
            outcome = "missing"
        else:
            pred_value = field.get("value") or ""
            if pair.get("masked"):
                outcome = "masked_ok" if is_mask(pred_value, cfg) else "mask_lost"
            elif norm_text(gold_value) == norm_text(pred_value):
                outcome = "exact"
            elif not norm_text(gold_value):
                outcome = "blank_filled"
            elif not norm_text(pred_value):
                outcome = "value_dropped"
            elif norm_loose(gold_value) == norm_loose(pred_value):
                outcome = "normalised"
            else:
                g, p = parse_number(gold_value, cfg), parse_number(pred_value, cfg)
                outcome = "normalised" if g is not None and compare_number(g, p) in ("exact", "precision_mismatch") \
                    else "value_mismatch"
        outcomes[outcome] += 1
        if outcome in ("exact", "masked_ok"):
            exact += 1
            normalised += 1
        elif outcome == "normalised":
            normalised += 1
        rows.append({"key": pair["key"], "occurrence": index, "outcome": outcome,
                     "pred": None if field is None else field.get("value")})
    if complete:
        denominator = len(pred_fields)
    else:
        denominator = sum(1 for key, _ in pred_keys if key in gold_names)
    result = {"outcomes": dict(sorted(outcomes.items())), "pairs": rows, "complete": complete,
              "blank_filled": outcomes["blank_filled"], "value_dropped": outcomes["value_dropped"],
              "extra_pred": max(0, denominator - sum(1 for k in gold_keys if k in pred_by))}
    for name, matched in (("exact", exact), ("normalised", normalised)):
        recall = rate(matched, len(gold_pairs), "no_gold_pairs")
        precision = rate(matched, denominator, "no_pred_pairs")
        result[name] = {"matched": matched, "gold": len(gold_pairs), "pred": denominator,
                        "recall": recall, "precision": precision, "f1": f1(precision["value"], recall["value"])}
    return result


# ----------------------------------------------------------------------------------------------------- keyed cells
def _key_cell(row: list[Any], key_column_index: int | None) -> str:
    if key_column_index is not None:
        return norm_loose(row[key_column_index]) if key_column_index < len(row) else ""
    return next((norm_loose(cell) for cell in row if norm_loose(cell)), "")


def keyed_cell_scores(cells: list[dict], tables: list[dict], cfg: dict | None = None,
                      key_column_index: int | None = None) -> dict:
    """Per gold cell: the row whose key equals ``row_key`` and the column named ``column`` (or at ``column_index``),
    searched over ``tables`` (``{"grid", "header_rows"}``) in order (design 2.4.6)."""
    cfg = cfg or DEFAULT_CONFIG
    outcomes: Counter = Counter()
    rows = []
    for cell in cells:
        outcome, pred, where = "row_not_found", None, None
        for t_index, table in enumerate(tables):
            grid, header_rows = table.get("grid") or [], table.get("header_rows") or 0
            body = grid[header_rows:]
            match_rows = [r for r in body if _key_cell(r, key_column_index) == norm_loose(cell["row_key"])]
            if not match_rows:
                continue
            if cell.get("column_index") is not None:
                column = cell["column_index"]
                if column >= _width(grid):
                    outcome = "column_not_found"
                    continue
            else:
                labels = column_labels(grid, header_rows, _width(grid))
                if norm_loose(cell["column"]) not in labels:
                    outcome = "column_not_found"
                    continue
                column = labels.index(norm_loose(cell["column"]))
            row = match_rows[0]
            pred = row[column] if column < len(row) else ""
            outcome, _ = compare_cell(cell.get("value", ""), pred, cfg, masked=bool(cell.get("masked")))
            where = {"table": t_index, "column": column, "ambiguous_rows": len(match_rows) > 1}
            break
        outcomes[outcome] += 1
        rows.append({"row_key": cell["row_key"], "column": cell.get("column"), "gold": cell.get("value"),
                     "pred": pred, "outcome": outcome, "where": where})
    good = outcomes["exact"] + outcomes["masked_ok"]
    numeric = [r for r, c in zip(rows, cells) if not c.get("masked") and parse_number(c.get("value"), cfg) is not None]
    return {"outcomes": dict(sorted(outcomes.items())), "cells": rows, "exact": rate(good, len(cells), "no_cells"),
            "numeric_exact": rate(sum(1 for r in numeric if r["outcome"] == "exact"), len(numeric), "no_numeric_cells")}


# --------------------------------------------------------------------------------------------------------- phrases
def phrase_recall(phrases: list[str], haystack: str) -> dict:
    hay = norm_loose(haystack)
    found = [p for p in phrases if norm_loose(p) and norm_loose(p) in hay]
    missing = [p for p in phrases if p not in found]
    result = rate(len(found), len(phrases), "no_phrases")
    result["missing"] = missing
    return result


# ---------------------------------------------------------------------------------------------------- completeness
def completeness(files: list[dict], pages: list[dict], chunks: list[dict],
                 explanations: dict[tuple[str, int], str | None] | None = None) -> dict:
    """Release-level completeness without gold (design 2.4.8). ``explanations`` maps an empty page to its reason (or
    None when nothing explains it); ``None`` means no explanation source was available."""
    page_rows = Counter(row["file_id"] for row in pages)
    gap = {row["file_id"]: row.get("page_count", 0) - page_rows[row["file_id"]] for row in files}
    covered = {(chunk["file_id"], page) for chunk in chunks for page in (chunk.get("pages") or [chunk.get("page")])}
    empty = sorted((row["file_id"], row["page"]) for row in pages if (row["file_id"], row["page"]) not in covered)
    result: dict[str, Any] = {"page_count_gap": sum(gap.values()), "page_count_gap_by_file": dict(sorted(gap.items())),
                              "pages": len(pages), "empty_pages": len(empty),
                              "empty_page_list": [{"file_id": f, "page": p} for f, p in empty]}
    if explanations is None:
        result["silent_empty_pages"] = None
        result["silent_page_drop_rate"] = {"numerator": len(empty), "denominator": len(pages), "value": None,
                                           "reason": "explanation_not_evaluated"}
        return result
    silent = [key for key in empty if not explanations.get(key)]
    result["silent_empty_pages"] = len(silent)
    result["silent_page_list"] = [{"file_id": f, "page": p} for f, p in silent]
    result["explained"] = {f"{f}:p{p}": explanations[(f, p)] for f, p in empty if explanations.get((f, p))}
    result["silent_page_drop_rate"] = rate(len(silent), len(pages), "no_pages")
    return result


# ---------------------------------------------------------------------------------------------------------- triage
def triage(items: Iterable[tuple[bool, bool]]) -> dict:
    """Confusion of (defective, flagged_review) pairs; precision/recall of the ``review`` flag as a defect detector."""
    counts = Counter()
    for defective, flagged in items:
        counts[("TP" if flagged else "FN") if defective else ("FP" if flagged else "TN")] += 1
    tp, fp, fn, tn = (counts[k] for k in ("TP", "FP", "FN", "TN"))
    precision = rate(tp, tp + fp, "no_flagged_cases")
    recall = rate(tp, tp + fn, "no_defective_cases")
    return {"TP": tp, "FP": fp, "FN": fn, "TN": tn, "n": tp + fp + fn + tn, "precision": precision, "recall": recall,
            "f1": f1(precision["value"], recall["value"])}


def cohen_kappa(pairs: Iterable[tuple[bool, bool | None]]) -> dict:
    """Cohen's kappa of two binary raters; a judge label ``None`` is an abstention and is removed first."""
    items = list(pairs)
    kept = [(g, j) for g, j in items if j is not None]
    abstained = len(items) - len(kept)
    n = len(kept)
    if n == 0:
        return {"n": 0, "abstained": abstained, "p_o": None, "p_e": None, "kappa": None, "reason": "no_items"}
    a = sum(1 for g, j in kept if g and j)
    d = sum(1 for g, j in kept if not g and not j)
    p_o = Fraction(a + d, n)
    g1, j1 = Fraction(sum(1 for g, _ in kept if g), n), Fraction(sum(1 for _, j in kept if j), n)
    p_e = g1 * j1 + (1 - g1) * (1 - j1)
    if p_e == 1:
        return {"n": n, "abstained": abstained, "p_o": p_o, "p_e": p_e, "kappa": None,
                "reason": "degenerate_single_category"}
    return {"n": n, "abstained": abstained, "p_o": p_o, "p_e": p_e, "kappa": (p_o - p_e) / (1 - p_e), "reason": None}


def binary_calibration(pairs: Iterable[tuple[bool, bool | None]]) -> dict:
    """Precision/recall/F1 of a judge's ``defective`` verdict against gold ``defective``, plus kappa."""
    items = list(pairs)
    kept = [(g, j) for g, j in items if j is not None]
    result = triage(kept)
    result.update({"kappa": cohen_kappa(items)})
    tn, fp = result["TN"], result["FP"]
    result["specificity"] = rate(tn, tn + fp, "no_ok_cases")
    return result


def wilson(k: int, n: int, z: float = 1.96) -> dict:
    """Wilson score interval for k successes in n; n = 0 -> ``None``, ``no_items``."""
    if n == 0:
        return {"low": None, "high": None, "reason": "no_items"}
    p = k / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return {"low": max(0.0, centre - half), "high": min(1.0, centre + half), "reason": None}


def rogan_gladen(flag_rate: Fraction | float, sensitivity: Fraction | float | None, specificity: Fraction | float | None,
                 kappa: Fraction | float | None) -> dict:
    """Prevalence estimate ``(flag_rate + spec - 1) / (sens + spec - 1)`` clipped to [0, 1]; only for a calibrated judge."""
    if sensitivity is None or specificity is None or kappa is None or sensitivity + specificity <= 1:
        return {"value": None, "reason": "judge_not_calibrated"}
    value = (flag_rate + specificity - 1) / (sensitivity + specificity - 1)
    return {"value": min(1, max(0, value)), "reason": None}
