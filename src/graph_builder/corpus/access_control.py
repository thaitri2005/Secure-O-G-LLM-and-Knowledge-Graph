"""Record-level sensitivity labels for a K1 release, written as the ``security_metadata.jsonl`` sidecar.

Rules live in ``configs/corpus/access_control.json`` (schema ``access-rules/1``). Signals come only from the printed
content of each record (form fields, form ``reference_text``, table headers and cells, chunk text); the file's
``document_type`` sets only the baseline tier. The classifier never reads ``doc_id``, ``original_name`` or paths, so a
renamed file gets the same labels. Evidence holds rule ids, printed labels, locations and value shapes, never the
restricted value itself (an unsalted hash of a short number is reversible, so no hash is stored either).

Access is decided per record (field-level redaction is out of scope); ``restricted_field_indices`` and
``reference_text_restricted`` on form rows are hints for a later redaction step only.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Mapping
import unicodedata

SCHEMA_VERSION = "access-rules/1"
ROW_SCHEMA_VERSION = "k1-security/1"
REPO = Path(__file__).resolve().parents[3]
DEFAULT_RULES = REPO / "configs/corpus/access_control.json"

TOP_KEYS = {"schema_version", "description", "tiers", "document_type_baseline", "mask_values", "money_value",
            "reference_value", "currency_amount", "value_token", "signals"}
REQUIRED_TOP = TOP_KEYS - {"description"}
PATTERN_NAMES = ("money_value", "reference_value", "currency_amount", "value_token")
TIER_NAMES = ("technical_standard", "operational_internal", "confidential_financial")
ROLE = re.compile(r"^[a-z][a-z_]{1,40}$")
RULE_KEYS = {
    "label_value": ({"rule_id", "tier", "kind", "label", "value"}, {"description"}),
    "table_column": ({"rule_id", "tier", "kind", "header", "value", "min_values"}, {"description"}),
    "text": ({"rule_id", "tier", "kind", "pattern"}, {"description"}),
}
VALUE_SHAPES = {"money_value": "money", "reference_value": "reference"}
RECORD_TYPES = ("file", "page", "parent", "table", "form", "chunk")
DIGIT = re.compile(r"\d")
AMBIGUOUS_HEADER = re.compile(r":[ \t]*\S")
SLASH = re.compile(r"[ \t]*/[ \t]*")


@dataclass(frozen=True)
class Rule:
    rule_id: str
    tier: str
    kind: str
    label: re.Pattern | None = None
    header: re.Pattern | None = None
    value: re.Pattern | None = None
    value_shape: str = "text"
    pattern: re.Pattern | None = None
    min_values: int = 1


@dataclass(frozen=True)
class Rules:
    raw: dict
    sha256: str
    rank: dict
    roles: dict
    tiers: tuple
    baseline: dict
    masks: tuple
    value_token: re.Pattern
    currency_amount: re.Pattern
    label_rules: tuple
    column_rules: tuple
    text_rules: tuple

    @property
    def top_tier(self) -> str:
        return self.tiers[-1]


def canonical_sha256(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _compile(text: Any, where: str) -> re.Pattern:
    if not isinstance(text, str) or not text:
        raise ValueError(f"access rules: {where} must be a non-empty regex string")
    try:
        return re.compile(text)
    except re.error as error:
        raise ValueError(f"access rules: {where} does not compile: {error}") from None


def load_rules(source: Path | str | Mapping) -> Rules:
    """Validate and compile the rules (a path to the JSON file or the parsed object); invalid -> ``ValueError``."""
    if isinstance(source, Mapping):
        raw = json.loads(json.dumps(source))
    else:
        path = Path(source)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"access rules: cannot read {path.name}: {error}") from None
    if not isinstance(raw, dict):
        raise ValueError("access rules: top level must be an object")
    unknown = set(raw) - TOP_KEYS
    if unknown:
        raise ValueError(f"access rules: unknown keys {sorted(unknown)}")
    missing = REQUIRED_TOP - set(raw)
    if missing:
        raise ValueError(f"access rules: missing keys {sorted(missing)}")
    if raw["schema_version"] != SCHEMA_VERSION:
        raise ValueError(f"access rules: schema_version must be {SCHEMA_VERSION!r}")

    tiers = raw["tiers"]
    if not isinstance(tiers, list) or sorted(t.get("tier") for t in tiers if isinstance(t, dict)) != sorted(TIER_NAMES) \
            or len(tiers) != len(TIER_NAMES):
        raise ValueError(f"access rules: tiers must be exactly {list(TIER_NAMES)}")
    rank, roles = {}, {}
    for item in tiers:
        if set(item) != {"tier", "rank", "allowed_roles"}:
            raise ValueError(f"access rules: tier {item.get('tier')!r} needs exactly tier, rank, allowed_roles")
        if not isinstance(item["rank"], int) or isinstance(item["rank"], bool):
            raise ValueError(f"access rules: tier {item['tier']!r} rank must be an integer")
        allowed = item["allowed_roles"]
        if not isinstance(allowed, list) or not allowed or not all(isinstance(r, str) and ROLE.match(r) for r in allowed) \
                or len(set(allowed)) != len(allowed):
            raise ValueError(f"access rules: tier {item['tier']!r} allowed_roles must be distinct names matching {ROLE.pattern}")
        rank[item["tier"]] = item["rank"]
        roles[item["tier"]] = tuple(sorted(allowed))
    if len(set(rank.values())) != len(rank):
        raise ValueError("access rules: tier ranks must be distinct")
    ordered = tuple(sorted(rank, key=rank.get))

    baseline = raw["document_type_baseline"]
    if not isinstance(baseline, dict) or "default" not in baseline:
        raise ValueError("access rules: document_type_baseline needs a 'default' entry")
    for key, tier in baseline.items():
        if tier not in rank:
            raise ValueError(f"access rules: document_type_baseline[{key!r}] = {tier!r} is not a tier")

    masks = raw["mask_values"]
    if not isinstance(masks, list) or not masks:
        raise ValueError("access rules: mask_values must be a non-empty list")
    compiled_masks = tuple(_compile(m, f"mask_values[{i}]") for i, m in enumerate(masks))
    named = {name: _compile(raw[name], name) for name in PATTERN_NAMES}
    if "v" not in named["value_token"].groupindex:
        raise ValueError("access rules: value_token needs a named group 'v'")

    def value_pattern(text: Any, where: str) -> tuple[re.Pattern, str]:
        if isinstance(text, str) and text in named:
            return named[text], VALUE_SHAPES.get(text, "text")
        return _compile(text, where), "text"

    signals = raw["signals"]
    if not isinstance(signals, list) or not signals:
        raise ValueError("access rules: signals must be a non-empty list")
    label_rules, column_rules, text_rules, ids = [], [], [], set()
    for index, item in enumerate(signals):
        where = f"signals[{index}]"
        if not isinstance(item, dict) or item.get("kind") not in RULE_KEYS:
            raise ValueError(f"access rules: {where}.kind must be one of {sorted(RULE_KEYS)}")
        required, optional = RULE_KEYS[item["kind"]]
        if set(item) - required - optional or required - set(item):
            raise ValueError(f"access rules: {where} needs exactly {sorted(required)} (optional {sorted(optional)})")
        rule_id = item["rule_id"]
        if not isinstance(rule_id, str) or not ROLE.match(rule_id) or rule_id in ids:
            raise ValueError(f"access rules: {where}.rule_id must be a unique lower-case name")
        ids.add(rule_id)
        if item["tier"] not in rank:
            raise ValueError(f"access rules: {where}.tier {item['tier']!r} is not a tier")
        if item["kind"] == "label_value":
            value, shape = value_pattern(item["value"], f"{where}.value")
            label_rules.append(Rule(rule_id, item["tier"], "label_value", label=_compile(item["label"], f"{where}.label"),
                                    value=value, value_shape=shape))
        elif item["kind"] == "table_column":
            value, shape = value_pattern(item["value"], f"{where}.value")
            minimum = item["min_values"]
            if not isinstance(minimum, int) or isinstance(minimum, bool) or minimum < 1:
                raise ValueError(f"access rules: {where}.min_values must be an integer >= 1")
            column_rules.append(Rule(rule_id, item["tier"], "table_column",
                                     header=_compile(item["header"], f"{where}.header"), value=value,
                                     value_shape=shape, min_values=minimum))
        else:
            pattern, _ = value_pattern(item["pattern"], f"{where}.pattern")
            text_rules.append(Rule(rule_id, item["tier"], "text", pattern=pattern, value_shape="money"))
    return Rules(raw=raw, sha256=canonical_sha256(raw), rank=rank, roles=roles, tiers=ordered,
                 baseline=dict(baseline), masks=compiled_masks, value_token=named["value_token"],
                 currency_amount=named["currency_amount"], label_rules=tuple(label_rules),
                 column_rules=tuple(column_rules), text_rules=tuple(text_rules))


# ---------------------------------------------------------------------------------------------------- scanners


def _is_mask(text: str, rules: Rules) -> bool:
    """A printed mask (``---``, ``n/a``, ``*``) or masks joined by ``/`` (``--- / ---``)."""
    text = text.strip()
    if not text:
        return False
    if any(m.search(text) for m in rules.masks):
        return True
    parts = SLASH.split(text)
    return len(parts) > 1 and all(part and any(m.search(part) for m in rules.masks) for part in parts)


def _entry(rule: Rule, where: str, location: dict, label: str | None, shape: str) -> dict:
    return {"rule_id": rule.rule_id, "tier": rule.tier, "where": where, "location": location, "label": label,
            "value_shape": shape, "page": None}


def _masked(rule: Rule, where: str, location: dict, label: str | None, reason: str, mask: str | None = None,
            counts: dict | None = None) -> dict:
    return {**_entry(rule, where, location, label, "masked"), "reason": reason, "mask": mask, "counts": counts}


def _decide(token: str, rule: Rule, rules: Rules) -> tuple[str | None, str, int]:
    """Classify a value token: ('masked' | 'signal' | None, used text, used length).

    The whole token (``a / b`` included) is tried first, then its first word, so a value followed by another label
    (``12 / Well Cost: 15``) is still read as ``12``.
    """
    first = token.split()[0] if token.split() else ""
    for candidate in dict.fromkeys((token, first)):
        if not candidate:
            continue
        if _is_mask(candidate, rules):
            return "masked", candidate, len(candidate)
        if rule.value.search(candidate):
            return "signal", candidate, len(candidate)
    return None, token, len(token)


def _scan_cell(cell: str, rules: Rules) -> list[tuple[str, dict, int, int]]:
    """Colon segmentation plus currency pass over one Markdown cell (or a line without ``|``).

    Returns ``(kind, entry_without_location, start, end)`` with offsets inside ``cell``.
    """
    found = []
    seg_start = 0
    index = cell.find(":")
    while index >= 0:
        if index >= seg_start:
            raw = cell[seg_start:index]
            segment = raw.strip()
            segment_offset = seg_start + len(raw) - len(raw.lstrip())
            match = rules.value_token.match(cell[index + 1:])
            token = match.group("v") if match else ""
            token_offset = index + 1 + (match.start("v") if match else 0)
            decided = []
            if segment and token:
                for rule in rules.label_rules:
                    label = rule.label.search(segment)
                    if not label:
                        continue
                    kind, used, length = _decide(token, rule, rules)
                    if kind is None:
                        continue
                    decided.append(length)
                    start, end, text = segment_offset + label.start(), token_offset + length, label.group(0).strip()
                    if kind == "masked":
                        found.append(("masked", _masked(rule, "", {}, text, "mask", used), start, end))
                    else:
                        found.append(("signal", _entry(rule, "", {}, text, rule.value_shape), start, end))
            # The next label starts after the value that was read; an unread token gives up only its first word,
            # so ``Depth: 12 / Well Cost: 15`` still offers ``/ Well Cost`` as the next label segment.
            consumed = min(decided) if decided else len(token.split()[0]) if token else 0
            seg_start = token_offset + consumed if token else index + 1
        index = cell.find(":", index + 1)
    for rule in rules.text_rules:
        for match in rule.pattern.finditer(cell):
            found.append(("signal", _entry(rule, "", {}, None, rule.value_shape), match.start(), match.end()))
    return found


def _scan_lines(text: str, rules: Rules, where: str, base: dict | None = None) -> tuple[list, list]:
    signals, masked = [], []
    # NFC so that decomposed Vietnamese letters match the rule text; offsets refer to the NFC line.
    for number, line in enumerate(unicodedata.normalize("NFC", text or "").splitlines()):
        offset = 0
        for cell in line.split("|"):
            for kind, entry, start, end in _scan_cell(cell, rules):
                entry["where"] = where
                entry["location"] = {**(base or {}), "line": number, "start": offset + start, "end": offset + end}
                (signals if kind == "signal" else masked).append(entry)
            offset += len(cell) + 1
    return signals, masked


def scan_text(text: str, rules: Rules, where: str = "line") -> tuple[list, list]:
    """Signals and masked entries of every line of ``text``; lines split at ``|`` first, then at colons (R3-1)."""
    return _scan_lines(text, rules, where)


def scan_field(key: str, value: Any, rules: Rules, index: int = 0) -> tuple[list, list]:
    """Signals of one form field: label rules on the key (one trailing ``:`` stripped), masks before values."""
    label_text = unicodedata.normalize("NFC", key or "").strip()
    if label_text.endswith(":"):
        label_text = label_text[:-1].rstrip()
    text = "" if value is None else unicodedata.normalize("NFC", str(value)).strip()
    signals, masked = [], []
    if not label_text or not text:
        return signals, masked
    for rule in rules.label_rules:
        label = rule.label.search(label_text)
        if not label:
            continue
        # A field key is a printed label on its own (not a segment that may hold an earlier value), so it is the
        # evidence label unless it holds a digit; then only the rule's own match is kept.
        evidence = _safe_label(label_text) or label.group(0).strip()
        location = {"field_index": index}
        if _is_mask(text, rules):
            masked.append(_masked(rule, "field", location, evidence, "mask", text))
        elif rule.value.search(text):
            signals.append(_entry(rule, "field", location, evidence, rule.value_shape))
    return signals, masked


def _row_pages(table: Mapping) -> dict[int, int]:
    pages = {}
    for part in table.get("parts") or []:
        for row in range(int(part.get("row_start") or 0), int(part.get("row_end") or 0)):
            pages.setdefault(row, part.get("page"))
    return pages


def _safe_label(text: str) -> str | None:
    """Header text as evidence only when it holds no digit (a digit could be a printed value)."""
    text = text.strip()
    return None if not text or DIGIT.search(text) else text


def scan_table(table: Mapping, rules: Rules) -> tuple[list, list]:
    """Column-header rule plus the text scan of every header and body cell."""
    grid = table.get("grid") or []
    header_rows = min(int(table.get("header_rows") or 0), len(grid))
    columns = max((len(row) for row in grid), default=0)
    row_pages = _row_pages(table)
    default_page = (table.get("pages") or [None])[0]
    signals, masked = [], []
    for col in range(columns):
        parts = [(r, grid[r][col].strip()) for r in range(header_rows) if col < len(grid[r]) and (grid[r][col] or "").strip()]
        if not parts:
            continue
        header = unicodedata.normalize("NFC", " ".join(dict.fromkeys(text for _, text in parts)))
        location = {"row": parts[0][0], "col": col}
        page = row_pages.get(parts[0][0], default_page)
        if AMBIGUOUS_HEADER.search(header):
            # A merged multi-label header never gives a column signal; it is recorded only when one of its
            # colon-separated parts is itself a financial label, so a reviewer can find the column.
            for rule in rules.column_rules:
                cues = [part.strip() for part in header.split(":") if part.strip() and (
                    rule.header.fullmatch(part.strip()) or any(r.label.search(part.strip()) for r in rules.label_rules
                                                               if r.tier == rule.tier))]
                if cues:
                    entry = _masked(rule, "header", location, _safe_label(cues[0]), "ambiguous_header")
                    entry["page"] = page
                    masked.append(entry)
            continue
        for rule in rules.column_rules:
            if not rule.header.fullmatch(header):
                continue
            counts = {"values": 0, "masked": 0, "non_matching": 0}
            first_value_row = None
            for r in range(header_rows, len(grid)):
                cell = (grid[r][col] if col < len(grid[r]) else "") or ""
                cell = cell.strip()
                if not cell:
                    continue
                if _is_mask(cell, rules):
                    counts["masked"] += 1
                elif rule.value.search(cell):
                    counts["values"] += 1
                    first_value_row = r if first_value_row is None else first_value_row
                else:
                    counts["non_matching"] += 1
            if counts["values"] >= rule.min_values:
                entry = _entry(rule, "header", location, _safe_label(header), rule.value_shape)
                entry["page"] = row_pages.get(first_value_row, default_page)
                signals.append(entry)
            elif counts["masked"] or counts["non_matching"]:
                entry = _masked(rule, "header", location, _safe_label(header), "column_without_values", counts=counts)
                entry["page"] = page
                masked.append(entry)
    cells = table.get("cells")
    if cells:
        items = sorted(((int(c["r"]), int(c["c"]), c.get("text") or "") for c in cells), key=lambda x: (x[0], x[1]))
    else:
        items = [(r, c, text or "") for r, row in enumerate(grid) for c, text in enumerate(row)]
    for r, c, text in items:
        cell_signals, cell_masked = _scan_lines(text, rules, "cell", {"row": r, "col": c})
        for entry in cell_signals + cell_masked:
            entry["page"] = row_pages.get(r, default_page)
        signals += cell_signals
        masked += cell_masked
    return signals, masked


# ---------------------------------------------------------------------------------------------------- release


def _read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def release_data(release: Path | str | Mapping) -> dict:
    """The six row groups and the manifest of a release folder, or a mapping that already holds them."""
    if isinstance(release, Mapping):
        return {"manifest": release.get("manifest") or {},
                **{name: list(release.get(name) or []) for name in ("files", "pages", "parents", "tables", "forms", "chunks")}}
    folder = Path(release)
    data = {"manifest": json.loads((folder / "manifest.json").read_text(encoding="utf-8"))}
    for name in ("files", "pages", "parents", "tables", "forms", "chunks"):
        data[name] = _read_jsonl(folder / f"{name}.jsonl")
    return data


def _pages_of(record: Mapping) -> set[int]:
    pages = set(record.get("pages") or [])
    if isinstance(record.get("page"), int):
        pages.add(record["page"])
    pages.update(region.get("page") for region in record.get("regions") or [] if isinstance(region.get("page"), int))
    return pages


class _Classifier:
    def __init__(self, data: dict, rules: Rules):
        self.data, self.rules = data, rules
        self.rank, self.tiers = rules.rank, rules.tiers
        self.identity = data["manifest"].get("identity")

    def max_rank(self, entries) -> int:
        return max((self.rank[e["tier"]] for e in entries), default=-1)

    def row(self, record_type: str, file_id: str, record_id: str | None, final: int, base: int, own: int,
            sources: list[str], signals: list, masked: list, **ids) -> dict:
        tier = self.tiers[final]
        if own >= final:
            decision, inherited = "signal", None
        elif final > base:
            decision, inherited = "inherited", sorted(set(sources))
        else:
            decision, inherited = "baseline", None
        row = {"schema_version": ROW_SCHEMA_VERSION, "release_identity": self.identity, "record_type": record_type,
               "record_id": record_id, "file_id": file_id, "page": None, "chunk_id": None, "table_id": None,
               "form_id": None, "parent_id": None, "sensitivity": tier, "allowed_roles": list(self.rules.roles[tier]),
               "decision": decision, "inherited_from": inherited, "signals": signals, "masked_signals": masked,
               "rules_sha256": self.rules.sha256, "restricted_field_indices": None, "reference_text_restricted": None,
               "sensitivity_baseline": None, "sensitivity_max": None, "contains_tiers": None,
               "whole_document_roles": None, "restricted_record_count": None}
        row.update(ids)
        return row

    def run(self) -> list[dict]:
        data, rules, rank = self.data, self.rules, self.rank
        base = {}
        for file in data["files"]:
            tier = rules.baseline.get(file.get("document_type"), rules.baseline["default"])
            base[file["file_id"]] = rank[tier]

        def baseline(file_id: str) -> int:
            return base.get(file_id, rank[rules.baseline["default"]])

        tables = {t["table_id"]: t for t in data["tables"]}
        forms = {f["form_id"]: f for f in data["forms"]}
        chunk_scan = {}
        for chunk in data["chunks"]:
            signals, masked = scan_text(chunk.get("text") or "", rules, "line")
            for entry in signals + masked:
                entry["page"] = chunk.get("page")
            chunk_scan[chunk["chunk_id"]] = (signals, masked)
        chunks_of = defaultdict(list)
        for chunk in data["chunks"]:
            owner = chunk.get("table_id") if chunk.get("table_id") in tables else (
                chunk.get("form_id") if chunk.get("form_id") in forms else None)
            if owner is not None:
                chunks_of[owner].append(chunk["chunk_id"])

        final, owner_rank, rows_by_type = {}, {}, {name: [] for name in RECORD_TYPES}
        for table in data["tables"]:
            tid, fid = table["table_id"], table["file_id"]
            signals, masked = scan_table(table, rules)
            own = self.max_rank(signals)
            child = max((self.max_rank(chunk_scan[c][0]) for c in chunks_of[tid]), default=-1)
            value = max(baseline(fid), own, child)
            final[tid] = owner_rank[tid] = value
            sources = [c for c in chunks_of[tid] if self.max_rank(chunk_scan[c][0]) == value]
            rows_by_type["table"].append(self.row("table", fid, tid, value, baseline(fid), own, sources, signals,
                                                  masked, table_id=tid))
        for form in data["forms"]:
            form_id, fid = form["form_id"], form["file_id"]
            signals, masked = [], []
            restricted = []
            for index, field in enumerate(form.get("fields") or []):
                s, m = scan_field(field.get("key"), field.get("value"), rules, index)
                if any(e["tier"] == rules.top_tier for e in s):
                    restricted.append(index)
                signals += s
                masked += m
            ref_signals, ref_masked = scan_text(form.get("reference_text") or "", rules, "reference_text")
            signals += ref_signals
            masked += ref_masked
            for entry in signals + masked:
                entry["page"] = form.get("page")
            own = self.max_rank(signals)
            child = max((self.max_rank(chunk_scan[c][0]) for c in chunks_of[form_id]), default=-1)
            value = max(baseline(fid), own, child)
            final[form_id] = owner_rank[form_id] = value
            sources = [c for c in chunks_of[form_id] if self.max_rank(chunk_scan[c][0]) == value]
            row = self.row("form", fid, form_id, value, baseline(fid), own, sources, signals, masked, form_id=form_id)
            row["restricted_field_indices"] = sorted(restricted)
            row["reference_text_restricted"] = any(e["tier"] == rules.top_tier for e in ref_signals)
            rows_by_type["form"].append(row)
        for chunk in data["chunks"]:
            cid, fid = chunk["chunk_id"], chunk["file_id"]
            signals, masked = chunk_scan[cid]
            own = self.max_rank(signals)
            owner = chunk.get("table_id") if chunk.get("table_id") in tables else (
                chunk.get("form_id") if chunk.get("form_id") in forms else None)
            inherited = owner_rank[owner] if owner is not None else -1
            value = max(baseline(fid), own, inherited)
            final[cid] = value
            rows_by_type["chunk"].append(self.row(
                "chunk", fid, cid, value, baseline(fid), own, [owner] if owner is not None and inherited == value else [],
                signals, masked, chunk_id=cid, table_id=chunk.get("table_id"), form_id=chunk.get("form_id"),
                parent_id=chunk.get("parent_id")))
        children = defaultdict(list)
        for chunk in data["chunks"]:
            if chunk.get("parent_id"):
                children[chunk["parent_id"]].append(chunk["chunk_id"])
        for parent in data["parents"]:
            pid, fid = parent["parent_id"], parent["file_id"]
            value = max([baseline(fid)] + [final[c] for c in children[pid]])
            final[("parent", pid)] = value
            sources = [c for c in children[pid] if final[c] == value]
            rows_by_type["parent"].append(self.row("parent", fid, pid, value, baseline(fid), -1, sources, [], [],
                                                   parent_id=pid))
        on_page = defaultdict(list)
        for group, key in (("tables", "table_id"), ("forms", "form_id"), ("chunks", "chunk_id")):
            for record in data[group]:
                for page in _pages_of(record):
                    on_page[(record["file_id"], page)].append(record[key])
        for page in data["pages"]:
            fid, number = page["file_id"], page["page"]
            ids = on_page[(fid, number)]
            value = max([baseline(fid)] + [final[i] for i in ids])
            row = self.row("page", fid, None, value, baseline(fid), -1, [i for i in ids if final[i] == value], [], [])
            row["page"] = number
            rows_by_type["page"].append(row)
        per_file = defaultdict(list)
        for name in ("page", "parent", "table", "form", "chunk"):
            for row in rows_by_type[name]:
                per_file[row["file_id"]].append(row)
        for file in data["files"]:
            fid = file["file_id"]
            b = baseline(fid)
            records = per_file[fid]
            top = max([b] + [rank[r["sensitivity"]] for r in records])
            row = self.row("file", fid, fid, b, b, -1, [], [], [])
            row.update(sensitivity_baseline=self.tiers[b], sensitivity_max=self.tiers[top],
                       contains_tiers=[t for t in self.tiers if any(r["sensitivity"] == t for r in records)],
                       whole_document_roles=list(rules.roles[self.tiers[top]]),
                       restricted_record_count=sum(1 for r in records if r["record_type"] != "page"
                                                   and r["allowed_roles"] != row["allowed_roles"]))
            rows_by_type["file"].append(row)
        return [row for name in RECORD_TYPES for row in rows_by_type[name]]


def classify_release(release: Path | str | Mapping, rules: Rules) -> list[dict]:
    """Security rows for every file, page, parent, table, form and chunk, in that order and release order."""
    rows = _Classifier(release_data(release), rules).run()
    seen = set()
    for row in rows:
        key = (row["record_type"], row["file_id"], row["record_id"], row["page"])
        if key in seen:
            raise ValueError(f"duplicate security row key {key}")
        seen.add(key)
    return rows


def counts(rows: list[dict]) -> dict:
    by_tier = {}
    for row in rows:
        by_tier.setdefault(row["sensitivity"], {}).setdefault(row["record_type"], 0)
        by_tier[row["sensitivity"]][row["record_type"]] += 1
    return {"by_tier": {tier: dict(sorted(types.items())) for tier, types in sorted(by_tier.items())},
            "signals": sum(len(r["signals"]) for r in rows),
            "masked_signals": sum(len(r["masked_signals"]) for r in rows)}


def sidecar_emitter(ctx):
    """Emitter for ``security_metadata.jsonl`` (registered in ``configs/corpus/sidecar_emitters/``)."""
    from .sidecars import EmitterOutput

    rules = load_rules(ctx.config_path if ctx.config_path is not None else DEFAULT_RULES)
    rows = classify_release(ctx.release, rules)
    return EmitterOutput(rows=rows, counts=counts(rows), inputs={"release": "evaluated"})
