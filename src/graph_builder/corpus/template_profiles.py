"""Report family / vendor recognition from page content, and the ``rimbase_ddr`` layout profile (WS4, design 5.1).

Two independent questions, both answered from the printed page, never from file names, document ids or page numbers:

1. Which report family is this document (``classify_header`` / ``classify_pdf``)? A content-based first-page header
   classifier for daily drilling reports, end-of-well reports and completion reports in English and Vietnamese (with
   or without diacritics), with vendor keywords (WellView, OpenWells, PVN) and the RIMBase layout signature. It returns
   a status (``SUPPORTED`` / ``AMBIGUOUS`` / ``UNSUPPORTED`` / ``PARSING_FAILURE``), confidence, margin and reasons.
   It only proposes a type: the K1 builder records it (observe) and applies it only with the opt-in K1 key
   ``content_document_type``.
2. Does the RIMBase daily-report layout apply on this page (``page_profile`` / ``report_spans``)? ``rimbase_ddr`` is
   the name of today's RIMBase rule set (template forms, lower form blocks, Operations Summary rebuild, report
   boundaries). A page belongs to a RIMBase report when it is a header page (the same gate ``forms.extract_auto`` uses,
   by construction through ``forms.template_match``) or a continuation page of one (within ``max_continuation_pages``
   and with the same printed well and report date). By default the builder only records where the governed rules fired
   (observe); with ``template_profiles.enforce`` the governed rules skip pages outside every RIMBase report and each
   skip is recorded with reason ``template_profile_mismatch``.

Every function below is pure over the text, rows and layers it is given, except ``classify_pdf`` and
``profile_spans``, which read the PDF through the document-scoped text-layer cache.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
from statistics import median
from typing import Any, Callable, Iterable
import unicodedata

REPO = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG = REPO / "configs/corpus/template_profiles.json"
SCHEMA_VERSION = "template-profiles/1"
DECISIONS_SCHEMA_VERSION = "k1-template-decisions/1"
GOVERNED_RULES = ("forms.template", "form_blocks.block_only", "table_rules.operations_summary", "report_boundaries")
CLASSIFIER_NUMBERS = {"header_fraction": (0, 1), "min_confidence": (0, 1), "min_margin": (0, 1),
                      "title_phrase_gap_em": (0, 50)}
CLASSIFIER_INTEGERS = {"max_pages": (1, 20), "fallback_lines": (1, 200)}
SUPPORTED, AMBIGUOUS, UNSUPPORTED, PARSING_FAILURE = "SUPPORTED", "AMBIGUOUS", "UNSUPPORTED", "PARSING_FAILURE"
TITLE_SCORE, SUPPORT_SCORE, SUPPORT_MAX = 0.6, 0.1, 0.4
# Letters that occur in Vietnamese but not in English: breve/circumflex/horn vowels, d-bar and the tone-marked vowels.
VIETNAMESE_LETTERS = re.compile(r"[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]")


# ---------------------------------------------------------------------------------------------------- config


def load_profiles(path: Path | str | None = None) -> dict:
    """Read and validate ``template_profiles.json`` (repo-relative paths resolve against the repository root)."""
    resolved = resolve(path) if path is not None else DEFAULT_CONFIG
    try:
        raw = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"template profiles {resolved.name} cannot be read: {error}") from None
    return validate_profiles(raw)


def resolve(path: Path | str) -> Path:
    return (REPO / Path(path)).resolve()


def _strings(name: str, value: Any, allow_empty: bool = False) -> list[str]:
    if not isinstance(value, list) or (not value and not allow_empty) or any(not isinstance(v, str) or not v.strip()
                                                                            for v in value):
        raise ValueError(f"template profiles: {name} must be a {'' if allow_empty else 'non-empty '}list of strings")
    return value


def validate_profiles(config: Any) -> dict:
    """Every key is required and checked; a typo cannot silently change the recognised formats."""
    if not isinstance(config, dict) or set(config) != {"schema_version", "classifier", "profiles"} \
            or config["schema_version"] != SCHEMA_VERSION:
        raise ValueError(f"template profiles need exactly schema_version ({SCHEMA_VERSION!r}), classifier and profiles")
    classifier = config["classifier"]
    keys = set(CLASSIFIER_NUMBERS) | set(CLASSIFIER_INTEGERS) | {"families", "vendors"}
    if not isinstance(classifier, dict) or set(classifier) != keys:
        raise ValueError(f"template profiles: classifier needs exactly {sorted(keys)}")
    for key, (low, high) in CLASSIFIER_NUMBERS.items():
        if type(classifier[key]) not in (int, float) or not low < classifier[key] <= high:
            raise ValueError(f"template profiles: classifier {key} must be a number in ({low}, {high}]")
    for key, (low, high) in CLASSIFIER_INTEGERS.items():
        if type(classifier[key]) is not int or not low <= classifier[key] <= high:
            raise ValueError(f"template profiles: classifier {key} must be an integer from {low} to {high}")
    families = classifier["families"]
    if not isinstance(families, dict) or not families:
        raise ValueError("template profiles: classifier families must be a non-empty object")
    for name, family in families.items():
        if not isinstance(family, dict) or set(family) != {"document_type", "title", "support"} \
                or not isinstance(family["document_type"], str) or not family["document_type"]:
            raise ValueError(f"template profiles: family {name} needs exactly document_type, title and support")
        _strings(f"family {name} title", family["title"])
        _strings(f"family {name} support", family["support"], allow_empty=True)
    profiles = config["profiles"]
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError("template profiles: profiles must be a non-empty object")
    vendors = classifier["vendors"]
    if not isinstance(vendors, dict):
        raise ValueError("template profiles: classifier vendors must be an object")
    for name, vendor in vendors.items():
        if not isinstance(vendor, dict) or len(vendor) != 1 or not ({"keywords"} == set(vendor) or {"profile"} == set(vendor)):
            raise ValueError(f"template profiles: vendor {name} needs exactly one of keywords or profile")
        if "keywords" in vendor:
            _strings(f"vendor {name} keywords", vendor["keywords"])
        elif vendor["profile"] not in profiles:
            raise ValueError(f"template profiles: vendor {name} names an unknown profile {vendor['profile']!r}")
    profile_keys = {"label_template", "minimum_share_from", "required_text", "report_span", "governs", "not_governed"}
    for name, profile in profiles.items():
        if not isinstance(profile, dict) or set(profile) != profile_keys:
            raise ValueError(f"template profiles: profile {name} needs exactly {sorted(profile_keys)}")
        if not isinstance(profile["label_template"], str) or not resolve(profile["label_template"]).is_file():
            raise ValueError(f"template profiles: profile {name} label_template must name an existing file")
        if profile["minimum_share_from"] != "forms.minimum_label_share":
            raise ValueError(f"template profiles: profile {name} minimum_share_from must be forms.minimum_label_share")
        _strings(f"profile {name} required_text", profile["required_text"], allow_empty=True)
        span = profile["report_span"]
        if not isinstance(span, dict) or set(span) != {"max_continuation_pages", "context_keys"} \
                or type(span["max_continuation_pages"]) is not int or not 0 <= span["max_continuation_pages"] <= 50 \
                or not isinstance(span["context_keys"], list) \
                or any(key not in ("well", "report_date") for key in span["context_keys"]):
            raise ValueError(f"template profiles: profile {name} report_span needs max_continuation_pages (0-50) and "
                             "context_keys (well and/or report_date)")
        governs = profile["governs"]
        if not isinstance(governs, list) or not governs or any(rule not in GOVERNED_RULES for rule in governs) \
                or len(set(governs)) != len(governs):
            raise ValueError(f"template profiles: profile {name} governs must be distinct names from {list(GOVERNED_RULES)}")
        if not isinstance(profile["not_governed"], dict) or any(not isinstance(v, str) for v in profile["not_governed"].values()):
            raise ValueError(f"template profiles: profile {name} not_governed must map rule names to reasons")
    return config


# ---------------------------------------------------------------------------------------------------- text


def norm_vi(text: str) -> str:
    """NFC, case-folded, whitespace collapsed: how a header phrase and a configured keyword are compared."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text).casefold()).strip()


def strip_diacritics(text: str) -> str:
    """The diacritic-free form (NFD without combining marks, d-bar -> d), for text typed or OCR-read without accents."""
    decomposed = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    return unicodedata.normalize("NFC", "".join(c for c in decomposed if not unicodedata.combining(c)))


def forms_of(text: str) -> tuple[str, str]:
    accented = norm_vi(text)
    return accented, strip_diacritics(accented)


def is_vietnamese(text: str) -> bool:
    return bool(VIETNAMESE_LETTERS.search(norm_vi(text)))


def contains_word(haystack: str, needle: str) -> bool:
    """Word-bounded substring test on already normalised text."""
    return re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", haystack) is not None


def keyword_hit(keyword: str, row_forms: Iterable[tuple[str, str]]) -> bool:
    accented, stripped = forms_of(keyword)
    return any(contains_word(row_accented, accented) or contains_word(row_stripped, stripped)
               for row_accented, row_stripped in row_forms)


def phrase_equals(phrase: str, title: str) -> bool:
    """A phrase is a title when it equals it after ``norm_vi`` (accented or diacritic-stripped), ignoring end punctuation."""
    trim = lambda s: s.strip(" .:;,-–—|")  # noqa: E731
    p_acc, p_str = (trim(s) for s in forms_of(phrase))
    t_acc, t_str = (trim(s) for s in forms_of(title))
    return bool(p_acc) and (p_acc == t_acc or p_str == t_str)


def row_text(row: Any) -> str:
    if isinstance(row, str):
        return row
    return " ".join(word["text"] for word in row["words"])


def row_phrases(row: Any, gap_em: float) -> list[str]:
    """Split a row at horizontal gaps wider than ``gap_em`` x the row's median glyph height (addendum R3-2).

    A plain string (no word boxes) is one phrase.
    """
    if isinstance(row, str):
        return [row] if row.strip() else []
    words = row["words"]
    if not words:
        return []
    glyph = median(w["bbox"][3] - w["bbox"][1] for w in words) or 1.0
    phrases, current = [], [words[0]["text"]]
    for previous, word in zip(words, words[1:]):
        if word["bbox"][0] - previous["bbox"][2] > gap_em * glyph:
            phrases.append(" ".join(current))
            current = []
        current.append(word["text"])
    phrases.append(" ".join(current))
    return phrases


# ---------------------------------------------------------------------------------------------------- classifier


def classify_header(lines: list, config: dict, *, rimbase_page: bool | None = None) -> dict:
    """Classify one page from its header rows (strings, or ``page_lines`` rows with word boxes).

    ``config`` is the whole template-profiles config (or its ``classifier`` block). ``rimbase_page`` is the
    ``page_profile`` match of the document's first page (vendor ``rimbase``); None means not evaluated.
    """
    classifier = config.get("classifier", config)
    texts = [row_text(row) for row in lines]
    if not any(text.strip() for text in texts):
        return _result(PARSING_FAILURE, reasons=["no_header_text"])
    row_forms = [forms_of(text) for text in texts if text.strip()]
    phrases = [phrase for row in lines for phrase in row_phrases(row, classifier["title_phrase_gap_em"])]
    scores, reasons, matched_keywords = {}, [], []
    for name, family in classifier["families"].items():
        titles = [t for t in family["title"] if any(phrase_equals(p, t) for p in phrases)]
        support = [s for s in dict.fromkeys(family["support"]) if keyword_hit(s, row_forms)]
        if not titles:
            continue
        score = TITLE_SCORE + min(SUPPORT_MAX, SUPPORT_SCORE * len(support))
        scores[name] = round(score, 6)
        reasons += [f"title:{name}:{titles[0]}"] + [f"support:{name}:{s}" for s in support]
        matched_keywords += titles[:1] + support
    vendor = None
    for name, spec in classifier["vendors"].items():
        if "keywords" in spec:
            hits = [k for k in spec["keywords"] if keyword_hit(k, row_forms)]
            if hits:
                vendor = name
                reasons.append(f"vendor:{name}:{hits[0]}")
                matched_keywords.append(hits[0])
                break
        elif rimbase_page:
            vendor = name
            reasons.append(f"vendor:{name}:page_profile:{spec['profile']}")
            break
    language = _language(matched_keywords, texts)
    if not scores:
        return _result(UNSUPPORTED, vendor=vendor, language=language, reasons=reasons + ["no_title_phrase"])
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    best, confidence = ranked[0]
    margin = round(confidence - (ranked[1][1] if len(ranked) > 1 else 0.0), 6)
    family = classifier["families"][best]
    if len(ranked) > 1 and margin < classifier["min_margin"]:
        return _result(AMBIGUOUS, vendor=vendor, language=language, confidence=confidence, margin=margin,
                       reasons=reasons + [f"ambiguous:{'|'.join(name for name, _ in ranked)}"], scores=scores)
    if confidence < classifier["min_confidence"]:
        return _result(UNSUPPORTED, vendor=vendor, language=language, confidence=confidence, margin=margin,
                       reasons=reasons + ["below_min_confidence"], scores=scores)
    return _result(SUPPORTED, family=best, document_type=family["document_type"], vendor=vendor, language=language,
                   confidence=confidence, margin=margin, reasons=reasons, scores=scores)


def _language(keywords: list[str], texts: list[str]) -> str:
    vietnamese = any(is_vietnamese(k) for k in keywords) or any(is_vietnamese(t) for t in texts)
    english = any(not is_vietnamese(k) for k in keywords)
    return "mixed" if vietnamese and english else "vi" if vietnamese else "en" if english else "und"


def _result(status: str, *, family: str = "unknown", document_type: str | None = None, vendor: str | None = None,
            language: str = "und", confidence: float = 0.0, margin: float = 0.0, reasons: list | None = None,
            scores: dict | None = None) -> dict:
    return {"status": status, "family": family, "document_type": document_type, "vendor": vendor,
            "language": language, "confidence": confidence, "margin": margin, "reasons": list(reasons or []),
            "scores": dict(scores or {})}


def header_rows(layer: dict, classifier: dict) -> list[dict]:
    """Upright rows in the top ``header_fraction`` of the page, else the first ``fallback_lines`` rows."""
    from .table_recognition import page_lines

    rows = page_lines(layer)
    kept = [row for row in rows if row["bottom"] <= layer["height"] * classifier["header_fraction"]]
    return kept or rows[:classifier["fallback_lines"]]


def classify_pdf(pdf: Path, page_records: list[dict], config: dict, *, rimbase_page: bool | None = None,
                 read_page: Callable[[int], dict] | None = None,
                 raw_texts: Callable[[list[int]], dict[int, str]] | None = None) -> dict:
    """Classify a document from the first ``max_pages`` pages whose K1 mode is ``text`` or ``hybrid``.

    The first page with a ``SUPPORTED`` result decides; otherwise the best-scoring page's result is reported. A
    document whose candidate pages all have an empty raw text gives ``PARSING_FAILURE`` / ``no_header_text``; a reader
    exception gives ``PARSING_FAILURE`` / ``reader_error``.
    """
    from .report_context import pdf_page_texts
    from .text_layer import source_page

    classifier = config["classifier"]
    read_page = read_page or (lambda number: source_page(pdf, number, upright=True))
    raw_texts = raw_texts or (lambda numbers: pdf_page_texts(pdf, numbers))
    candidates = [p["page"] for p in page_records if p.get("mode") in ("text", "hybrid")][:classifier["max_pages"]]
    if not candidates:
        result = _result(PARSING_FAILURE, reasons=["no_header_text"])
        result["detail"] = "no text or hybrid page among the document's pages"
        return dict(result, page=None, pages_tried=[])
    try:
        texts = raw_texts(candidates)
        if not any(texts[number].strip() for number in candidates):
            return dict(_result(PARSING_FAILURE, reasons=["no_header_text"]), page=None, pages_tried=candidates)
        results = []
        for number in candidates:
            if not texts[number].strip():
                continue
            result = classify_header(header_rows(read_page(number), classifier), config, rimbase_page=rimbase_page)
            result = dict(result, page=number, pages_tried=candidates)
            if result["status"] == SUPPORTED:
                return result
            results.append(result)
    except Exception as error:  # noqa: BLE001 - a reader failure is a recorded state, never a crash of the build
        return dict(_result(PARSING_FAILURE, reasons=["reader_error"]), detail=f"{type(error).__name__}: {error}",
                    page=None, pages_tried=candidates)
    order = {PARSING_FAILURE: 0, UNSUPPORTED: 1, AMBIGUOUS: 2}
    return max(results, key=lambda r: (r["confidence"], order.get(r["status"], 0), -r["page"]))


# ---------------------------------------------------------------------------------------------------- RIMBase profile


def page_profile(layer: dict | None, template: dict, minimum_share: float, profile: dict, *,
                 page: int | None = None, profile_name: str = "rimbase_ddr") -> dict:
    """The RIMBase header-page signature of one page; ``match`` equals the ``extract_auto`` header gate.

    ``layer`` is the upright text layer (None for an OCR page: ``match`` None, reason ``no_text_layer``).
    """
    from .forms import template_match

    number = page if page is not None else (layer or {}).get("page")
    if layer is None:
        return {"page": number, "profile": profile_name, "match": None, "label_share": None, "reasons": ["no_text_layer"]}
    share, matching = template_match(layer, template, minimum_share)
    missing = [text for text in profile["required_text"] if text not in layer["text"]]
    match = bool(matching and not missing)
    reasons = [f"label_share {share:.3f} {'>=' if share >= minimum_share else '<'} {minimum_share}"]
    reasons += [f"required_text_missing:{text}" for text in missing]
    return {"page": number, "profile": profile_name, "match": match, "label_share": round(share, 6), "reasons": reasons}


def printed_context(text: str, report_context_config: dict) -> dict | None:
    """Well and report date printed on one page (first matching pattern of each list, group 1), or None."""
    found = {}
    for key, patterns in (("well", report_context_config["well_patterns"]),
                          ("report_date", report_context_config["date_patterns"])):
        for pattern in patterns:
            hit = re.search(pattern, text)
            if hit:
                found[key] = hit.group(1)
                break
    return found or None


def report_spans(header_match: dict[int, bool | None], contexts: dict[int, dict | None], span_config: dict) -> dict[int, dict]:
    """Per page: ``match_basis`` ``header_page`` / ``report_continuation`` / ``none`` (with a reason), design 5.1."""
    limit, keys = span_config["max_continuation_pages"], span_config["context_keys"]
    result, open_header = {}, None
    for page in sorted(header_match):
        match = header_match[page]
        if match is True:
            open_header = page
            result[page] = {"match_basis": "header_page", "header_page": page}
            continue
        if match is None:
            open_header = None
            result[page] = {"match_basis": "none", "reason": "no_text_layer"}
            continue
        if open_header is None:
            result[page] = {"match_basis": "none", "reason": "no_preceding_header"}
            continue
        if page - open_header > limit:
            open_header = None
            result[page] = {"match_basis": "none", "reason": "beyond_max_continuation_pages"}
            continue
        mine, theirs = contexts.get(page) or {}, contexts.get(open_header) or {}
        if any(key in mine and key in theirs and mine[key] != theirs[key] for key in keys):
            open_header = None
            result[page] = {"match_basis": "none", "reason": "report_context_changed"}
            continue
        result[page] = {"match_basis": "report_continuation", "header_page": open_header}
    return result


def profile_spans(pdf: Path, page_records: list[dict], template: dict, minimum_share: float, profile: dict,
                  report_context_config: dict, *, profile_name: str = "rimbase_ddr",
                  read_page: Callable[[int], dict] | None = None,
                  raw_texts: Callable[[list[int]], dict[int, str]] | None = None) -> tuple[dict, dict]:
    """``page_profile`` and ``printed_context`` of every page, then ``report_spans``: (profiles by page, spans by page).

    A page whose profile or context cannot be computed gets ``match`` None with reason ``profile_error``, which ends
    any open span (design 8: the governed rules skip it in enforce mode).
    """
    from .report_context import pdf_page_texts
    from .text_layer import source_page

    read_page = read_page or (lambda number: source_page(pdf, number, upright=True))
    raw_texts = raw_texts or (lambda numbers: pdf_page_texts(pdf, numbers))
    numbers = [p["page"] for p in page_records]
    profiles, contexts = {}, {}
    try:
        texts = raw_texts(numbers)
    except Exception as error:  # noqa: BLE001
        texts, failure = {}, f"{type(error).__name__}: {error}"
    else:
        failure = None
    for record in page_records:
        number = record["page"]
        if failure is not None:
            profiles[number] = {"page": number, "profile": profile_name, "match": None, "label_share": None,
                                "reasons": ["profile_error"], "detail": failure}
            continue
        try:
            layer = read_page(number) if record.get("mode") in ("text", "hybrid") else None
            profiles[number] = page_profile(layer, template, minimum_share, profile, page=number, profile_name=profile_name)
            contexts[number] = printed_context(texts.get(number, ""), report_context_config)
        except Exception as error:  # noqa: BLE001
            profiles[number] = {"page": number, "profile": profile_name, "match": None, "label_share": None,
                                "reasons": ["profile_error"], "detail": f"{type(error).__name__}: {error}"}
    spans = report_spans({n: p["match"] for n, p in profiles.items()}, contexts, profile["report_span"])
    for number, profile_result in profiles.items():
        if "profile_error" in profile_result["reasons"]:
            spans[number] = {"match_basis": "none", "reason": "profile_error"}
        if contexts.get(number):
            spans[number] = dict(spans[number], printed_context=contexts[number])
    return profiles, spans


def in_span(spans: dict[int, dict], page: int) -> bool:
    return spans.get(page, {}).get("match_basis") in ("header_page", "report_continuation")


def decisions(profiles: dict, spans: dict, fired: dict[str, dict[int, int]], *, mode: str, profile_name: str,
              governs: list[str], skipped: list[dict] | None = None) -> dict:
    """The template-decisions record of one document (observe or enforce): pages, counts and outside-span pages.

    ``fired`` maps each evaluated governed rule to {page: number of records it produced there}; rules that did not
    run on this document are absent and reported as ``not_run``.
    """
    pages = []
    for number in sorted(profiles):
        entry = {"page": number, "match": profiles[number]["match"], "label_share": profiles[number]["label_share"],
                 **{k: v for k, v in spans[number].items()}}
        entry["fired"] = sorted(rule for rule, by_page in fired.items() if by_page.get(number))
        pages.append(entry)
    counts: dict[str, Any] = {"match_basis": {"header_page": 0, "report_continuation": 0, "none": 0}}
    for number in spans:
        counts["match_basis"][spans[number]["match_basis"]] += 1
    outside = {}
    for rule in governs:
        if rule not in fired:
            counts[rule] = "not_run"
            continue
        by_page = fired[rule]
        counts[rule] = {"fired_in_span": sum(n for p, n in by_page.items() if in_span(spans, p)),
                        "fired_outside_span": sum(n for p, n in by_page.items() if not in_span(spans, p))}
        outside[rule] = sorted(p for p, n in by_page.items() if n and not in_span(spans, p))
    record = {"status": "OK", "profile": profile_name, "mode": mode, "pages": pages, "counts": counts,
              "outside_span_pages": outside}
    if skipped is not None:
        record["skipped"] = skipped
    return record


def skip_findings(spans: dict[int, dict], rules: list[str]) -> list[dict]:
    """One ``template_profile_mismatch`` finding per (governed rule, page outside every RIMBase report)."""
    return [{"rule": rule, "page": page, "status": UNSUPPORTED, "reason": "template_profile_mismatch",
             "match_basis": "none", "detail": spans[page].get("reason")}
            for rule in rules for page in sorted(spans) if not in_span(spans, page)]


# ---------------------------------------------------------------------------------------------------- sidecar


def sidecar_emitter(ctx: Any) -> Any:
    """``template_decisions.json`` from the ``k1`` export findings (k1 path only): decisions per release file."""
    from .sidecars import EmitterOutput, SidecarError

    findings = ctx.export_findings or {}
    decisions_by_doc = findings.get("template_decisions")
    classification = findings.get("content_classification") or {}
    files = {row["doc_id"]: row["file_id"] for row in ctx.release["files"]}
    if decisions_by_doc is None:
        obj = {"schema_version": DECISIONS_SCHEMA_VERSION, "release_identity": ctx.release["manifest"].get("identity"),
               "status": "not_evaluated: export findings carry no template_decisions", "documents": {}}
        return EmitterOutput(obj=obj, counts={"documents": 0}, inputs={"template_decisions": "not_evaluated"})
    documents, counts = {}, {"documents": 0, "match_basis": {"header_page": 0, "report_continuation": 0, "none": 0},
                             "parsing_failures": 0}
    for doc_id, record in sorted(decisions_by_doc.items()):
        if doc_id not in files:
            raise SidecarError("cross_check_failed", f"template_decisions: document {doc_id!r} not in the release")
        entry = {"doc_id": doc_id, **record}
        if doc_id in classification:
            entry["content_classification"] = {k: classification[doc_id].get(k) for k in
                                               ("status", "family", "document_type", "vendor", "language", "confidence",
                                                "applied", "would_apply", "agrees_with_filename_rule")}
        documents[files[doc_id]] = entry
        counts["documents"] += 1
        if record.get("status") != "OK":
            counts["parsing_failures"] += 1
            continue
        for basis, number in record["counts"]["match_basis"].items():
            counts["match_basis"][basis] += number
    obj = {"schema_version": DECISIONS_SCHEMA_VERSION, "release_identity": ctx.release["manifest"].get("identity"),
           "status": "evaluated", "documents": documents}
    return EmitterOutput(obj=obj, counts=counts, inputs={"template_decisions": "evaluated"})
