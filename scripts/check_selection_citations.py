"""Check number, license identifier and cited quotation occurrences in repository evidence.

Citations use a repository-relative path, path:N-M for inclusive lines, or
path#ENTRY for a decision log entry. Cite prose with [src: ...] and give tables
a final Source column. Separate citations with semicolons. Headings, fenced code,
inline code identifiers and list numbering are outside the prose check.
Occurrence checks do not establish that a source assigns the value to the stated label.
"""
from __future__ import annotations

import argparse
from functools import lru_cache
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
DOCUMENT = ROOT / "docs/tracks/A-ingestion/SELECTION_RATIONALE_AND_LICENSES.md"
SOURCE = re.compile(r"\[src:\s*([^\]]+)\]")
INLINE_CODE = re.compile(r"`[^`]*`")
NUMBER = re.compile(r"(?<![\w.\-])\d+(?:[.,]\d+)*")
LICENSE = re.compile(
    r"(?<![\w.\-])(?:[a-z]+-)+\d+(?:\.\d+)+(?!\w|\.\d)"
    r"|\b(?:BSD-\d-Clause|BSD|MIT(?: License)?|Apache License 2\.0|Apache 2\.0 License)\b", re.I
)
QUOTE = re.compile(r'"([^"]+)"')
ENTRY = re.compile(r"^\*\*(?:[A-Z]-[A-Z]\d+|E\d+)\b")
FENCE = re.compile(r"^```+|^~~~+")


def normalize(text: str) -> str:
    return re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)


def evidence(root: Path, citation: str) -> str:
    path, _, entry = citation.partition("#")
    line_range = re.fullmatch(r"(.+?):(\d+)(?:-(\d+))?", path)
    if line_range:
        path, start, end = line_range.groups()
    file = (root / path).resolve()
    if not path or not file.is_relative_to(root) or Path(path).is_absolute() or (entry and line_range):
        raise ValueError(f"invalid repository citation {citation!r}")
    lines = file.read_text(encoding="utf-8").splitlines()
    if line_range:
        first, last = int(start), int(end or start)
        if not 1 <= first <= last <= len(lines):
            raise ValueError(f"invalid line range in {citation!r}")
        lines = lines[first - 1:last]
    if entry:
        heading = re.compile(r"^\*\*" + re.escape(entry) + r"(?:[ .]|\*\*)")
        first = next((i for i, line in enumerate(lines) if heading.match(line)), None)
        if first is None:
            raise ValueError(f"missing log entry in {citation!r}")
        last = next((i for i in range(first + 1, len(lines)) if ENTRY.match(lines[i]) or lines[i].startswith("#")),
                    len(lines))
        lines = lines[first:last]
    return normalize("\n".join(lines)).replace("`", "")


def cited_lines(markdown: str):
    fence = None
    source_table = None
    for number, line in enumerate(markdown.splitlines(), 1):
        stripped = line.strip()
        marker = FENCE.match(stripped)
        if marker:
            if fence is None:
                fence = marker[0]
            elif stripped.startswith(fence) and not stripped[len(marker[0]):].strip():
                fence = None
            source_table = None
            continue
        if fence is not None or not stripped or stripped.startswith("#"):
            source_table = None
            continue
        if stripped.startswith("|"):
            cells = re.split(r"(?<!\\)\|", stripped.strip("|"))
            if source_table is None:
                source_table = cells[-1].strip().casefold() == "source"
                continue
            if all(re.fullmatch(r"\s*:?-{3,}:?\s*", cell) for cell in cells):
                continue
            body = " ".join(cells[:-1] if source_table else cells)
            sources = [cells[-1]] if source_table else []
        else:
            source_table = None
            code_spans = [match.span() for match in INLINE_CODE.finditer(stripped)]
            sources = [match[1] for match in SOURCE.finditer(stripped)
                       if not any(first <= match.start() < last for first, last in code_spans)]
            body = re.sub(r"^(?:[-*]\s+)?\d+\.\s+", "", SOURCE.sub("", stripped))
        citations = [cite.strip().strip("`") for source in sources for cite in source.split(";") if cite.strip()]
        yield number, INLINE_CODE.sub(lambda m: m[0][1:-1] if LICENSE.fullmatch(m[0][1:-1]) else " ", body), citations


def check(document: Path, root: Path = ROOT) -> dict:
    problems = []
    checked_lines = numbers_checked = strings_checked = 0
    resolve = lru_cache(maxsize=None)(lambda citation: evidence(root.resolve(), citation))
    for number, body, citations in cited_lines(document.read_text(encoding="utf-8")):
        numbers = NUMBER.findall(normalize(body))
        strings = LICENSE.findall(body)
        if citations:
            strings += QUOTE.findall(body)
        checked_lines += bool(citations)
        numbers_checked += len(numbers)
        strings_checked += len(strings)
        sources = []
        for citation in citations:
            try:
                sources.append(resolve(citation))
            except (OSError, ValueError) as error:
                problems.append(f"line {number}: {citation}: {error}")
        for value in numbers:
            pattern = re.compile(r"(?<![\d.])" + re.escape(value) + r"(?!\d|\.\d)")
            if not any(pattern.search(source) for source in sources):
                problems.append(f"line {number}: number {value!r} missing from {citations or 'citations'}")
        for value in strings:
            if LICENSE.fullmatch(value):
                pattern = re.compile(r"(?<![\w-])" + re.escape(value) + r"(?!\w|\.\d)", re.I)
            else:
                pattern = re.compile(re.escape(value), re.I)
            if not any(pattern.search(source) for source in sources):
                problems.append(f"line {number}: string {value!r} missing from {citations or 'citations'}")
    return {"numbers": numbers_checked, "strings": strings_checked, "lines": checked_lines, "problems": problems}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("document", type=Path, nargs="?", default=DOCUMENT)
    result = check(parser.parse_args(argv).document)
    for problem in result["problems"]:
        print(problem)
    print(f"cited lines: {result['lines']}, numbers checked: {result['numbers']}, "
          f"license/quoted strings checked: {result['strings']}, problems: {len(result['problems'])}")
    return int(bool(result["problems"]))


if __name__ == "__main__":
    raise SystemExit(main())
