"""Check K1 data before it reaches the stores (plan R6).

    python platform/validate_k1.py data/interim/k1/demo-v3     # a K1 version 1 release folder
    python platform/validate_k1.py [chunks.jsonl]               # a K1 version 0 chunk file (default: data/processed/gdr_chunks_full.jsonl)

A version 1 release goes through Track A's validator (graph_builder.corpus.k1_validate: schemas, checksums, counts,
page rebuild), then through the rules PostgreSQL enforces in platform/sql/001_k1.sql, so a release the store would
refuse is named before a load starts: ID formats and the IDs each ID is built from, allowed values, every link to a
file, parent, table or form held by the release, no ID twice. A version 0 file is checked row by row against its
schema and the rules a schema cannot express. Exit code 0 when everything passes, 1 otherwise.
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "schemas" / "k1_chunk.v0.schema.json"
DEFAULT = ROOT / "data" / "processed" / "gdr_chunks_full.jsonl"


def check_rows(rows):
    """Return a list of (line number, chunk ID, problem) for every rule a row breaks."""
    validator = Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    problems, seen = [], {}
    for line, row in rows:
        chunk_id = row.get("chunk_id", "?") if isinstance(row, dict) else "?"
        for error in validator.iter_errors(row):
            where = "/".join(str(part) for part in error.path) or "row"
            problems.append((line, chunk_id, f"{where}: {error.message}"))
        if not isinstance(row, dict):
            continue
        # Rules across fields or rows, which JSON Schema cannot check.
        if chunk_id in seen:
            problems.append((line, chunk_id, f"duplicate chunk_id, first on line {seen[chunk_id]}"))
        seen.setdefault(chunk_id, line)
        doc_id = row.get("doc_id")
        if isinstance(chunk_id, str) and isinstance(doc_id, str) and not chunk_id.startswith(doc_id + "#c"):
            problems.append((line, chunk_id, f"chunk_id does not start with its doc_id '{doc_id}#c'"))
        table_id = row.get("table_id")
        if isinstance(table_id, str) and isinstance(doc_id, str) and not table_id.startswith(doc_id + "#t"):
            problems.append((line, chunk_id, f"table_id does not start with its doc_id '{doc_id}#t'"))
        start, end = row.get("row_start"), row.get("row_end")
        if isinstance(start, int) and isinstance(end, int) and end < start:
            problems.append((line, chunk_id, f"row_end {end} is before row_start {start}"))
        pages, page = row.get("pages"), row.get("page")
        if isinstance(pages, list) and pages and isinstance(page, int) and page != min(pages):
            problems.append((line, chunk_id, f"page {page} is not the first of pages {pages}"))
    return problems


def read_jsonl(path):
    """Yield (line number, parsed row); a line that is not JSON becomes a string row, which the schema rejects."""
    with open(path, encoding="utf-8") as handle:
        for number, text in enumerate(handle, start=1):
            if text.strip():
                try:
                    yield number, json.loads(text)
                except json.JSONDecodeError as error:
                    yield number, f"not JSON: {error}"


FILE_ID = re.compile(r"^f[0-9a-f]{16}$")
PARENT_ID = re.compile(r"^f[0-9a-f]{16}:[stf][1-9][0-9]*$")
TABLE_ID = re.compile(r"^f[0-9a-f]{16}:t[1-9][0-9]*$")
FORM_ID = re.compile(r"^f[0-9a-f]{16}:f[1-9][0-9]*$")
CHUNK_ID = re.compile(r"^f[0-9a-f]{16}:[stf][1-9][0-9]*:c[0-9]+$")
ALLOWED = {("pages", "status"): {"ok", "review", "missing"}, ("parents", "type"): {"section", "table", "form"},
           ("chunks", "type"): {"text", "table", "form"}, ("chunks", "quality"): {"ok", "review"}}
GROUPS = ("files", "pages", "parents", "tables", "forms", "chunks")
KEY = {"files": "file_id", "pages": "page_id", "parents": "parent_id", "tables": "table_id", "forms": "form_id",
       "chunks": "chunk_id"}


def store_rules(package: dict) -> list[str]:
    """The rules of platform/sql/001_k1.sql, on a release read into {group: rows}. One message per broken rule."""
    problems = []
    for group in GROUPS:
        for key, n in Counter(r.get(KEY[group]) for r in package[group]).items():
            if n > 1:
                problems.append(f"{group}: {KEY[group]} {key} appears {n} times")
        for (g, field), values in ALLOWED.items():
            if g == group:
                problems += [f"{group} {r.get(KEY[group])}: {field} {r.get(field)!r} is not one of {sorted(values)}"
                             for r in package[group] if r.get(field) not in values]
    files = {r["file_id"] for r in package["files"]}
    parents = {r["parent_id"] for r in package["parents"]}
    tables = {r["table_id"] for r in package["tables"]}
    forms = {r["form_id"] for r in package["forms"]}
    for r in package["files"]:
        fid = r["file_id"]
        if not FILE_ID.match(fid) or fid[1:] != str(r.get("sha256", ""))[:16]:
            problems.append(f"files {fid}: not f + the first 16 hex digits of its sha256")
        if not isinstance(r.get("page_count"), int) or r["page_count"] < 1:
            problems.append(f"files {fid}: page_count {r.get('page_count')!r} is not a positive whole number")
    seen_pages = Counter((r.get("file_id"), r.get("page")) for r in package["pages"])
    problems += [f"pages: page {p} of {f} appears {n} times" for (f, p), n in seen_pages.items() if n > 1]
    for r in package["pages"]:
        if r["page_id"] != f"{r['file_id']}:p{r['page']}" or not isinstance(r["page"], int) or r["page"] < 1:
            problems.append(f"pages {r['page_id']}: not <file_id>:p<page> with a page from 1")
    checks = (("parents", PARENT_ID), ("tables", TABLE_ID), ("forms", FORM_ID), ("chunks", CHUNK_ID))
    for group, pattern in checks:
        for r in package[group]:
            rid = r[KEY[group]]
            if not pattern.match(rid):
                problems.append(f"{group} {rid}: ID does not have the form of specification 5.11")
            if r.get("file_id") not in files:
                problems.append(f"{group} {rid}: file {r.get('file_id')} is not in the release")
            elif not rid.startswith(r["file_id"] + ":"):
                problems.append(f"{group} {rid}: ID does not start with its file {r['file_id']}")
    for r in package["forms"]:
        if not isinstance(r.get("page"), int) or r["page"] < 1:
            problems.append(f"forms {r['form_id']}: page {r.get('page')!r} is not a page from 1")
    for r in package["chunks"]:
        cid = r["chunk_id"]
        if r.get("parent_id") not in parents:
            problems.append(f"chunks {cid}: parent {r.get('parent_id')} is not in the release")
        if cid != f"{r.get('parent_id')}:c{r.get('child_index')}":
            problems.append(f"chunks {cid}: not <parent_id>:c<child_index>")
        if r.get("table_id") is not None and r["table_id"] not in tables:
            problems.append(f"chunks {cid}: table {r['table_id']} is not in the release")
        if r.get("form_id") is not None and r["form_id"] not in forms:
            problems.append(f"chunks {cid}: form {r['form_id']} is not in the release")
        if not isinstance(r.get("context"), dict):
            problems.append(f"chunks {cid}: no context object (the store reads its well and report date)")
    pairs = Counter((r.get("parent_id"), r.get("child_index")) for r in package["chunks"])
    problems += [f"chunks: child {c} of {p} appears {n} times" for (p, c), n in pairs.items() if n > 1]
    return problems


def check_release(directory: Path) -> list[str]:
    """Track A's validator, then store_rules; every problem as one line."""
    sys.path.insert(0, str(ROOT / "src"))
    from graph_builder.corpus.k1_validate import validate_k1
    problems = [f"Track A's validator: {p}" for p in validate_k1(directory)]
    package = {}
    for group in GROUPS:
        path = directory / f"{group}.jsonl"
        if not path.is_file():
            problems.append(f"no {group}.jsonl")
            return problems
        package[group] = [row for _, row in read_jsonl(path)]
        bad = [n for n, row in enumerate(package[group], 1) if not isinstance(row, dict)]
        if bad:
            problems.append(f"{group}.jsonl: line {bad[0]} is not JSON")
            return problems
    try:
        return problems + store_rules(package)
    except (KeyError, TypeError, AttributeError) as error:
        return problems + [f"a row lacks a field the store needs: {type(error).__name__}: {error}"]


def main(argv):
    path = Path(argv[1]) if len(argv) > 1 else DEFAULT
    if path.is_dir():
        problems = check_release(path)
        for message in problems:
            print(message)
        counts = json.loads((path / "manifest.json").read_text(encoding="utf-8")).get("counts", {}) \
            if (path / "manifest.json").is_file() else {}
        print(f"{path.name}: K1 version 1 release, {counts.get('chunks', '?')} chunks; "
              + ("passed" if not problems else f"{len(problems)} problems"))
        return 1 if problems else 0
    rows = list(read_jsonl(path))
    problems = check_rows(rows)
    failed = {line for line, _, _ in problems}
    for line, chunk_id, message in problems:
        print(f"line {line} ({chunk_id}): {message}")
    print(f"{path.name}: {len(rows)} chunks checked, {len(rows) - len(failed)} passed, {len(failed)} failed")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
