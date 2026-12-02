"""Compare two K1 release folders byte by byte and record by record (read-only).

    python scripts/compare_k1_releases.py BASE NEW [--json OUT]

For every file of either release: SHA256 and whether it is identical, different or present on one side only;
whether ``SHA256SUMS`` is identical; and for each record group (files, pages, tables, forms, parents, chunks) the ids
present on one side only, the ids whose record differs and whether the rows come in the same order.

Prints a short JSON summary. ``--json OUT`` writes the full report (every id list). Exit status: 0 when every file
is byte-identical and both releases hold the same files, 1 when anything differs, 2 when an input is not a readable
K1 release (a required file is missing or a JSONL line does not parse; the reason is printed on stderr).
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

GROUPS = {"files": "file_id", "pages": "page_id", "tables": "table_id", "forms": "form_id", "parents": "parent_id",
          "chunks": "chunk_id"}
REQUIRED = ("manifest.json", "SHA256SUMS", *(f"{group}.jsonl" for group in GROUPS))


class BadRelease(ValueError):
    """An input that is not a readable K1 release."""


def digests(root: Path) -> dict[str, str]:
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


def check_release(root: Path) -> None:
    if not root.is_dir():
        raise BadRelease(f"not a folder: {root}")
    missing = [name for name in REQUIRED if not (root / name).is_file()]
    if missing:
        raise BadRelease(f"{root}: missing {', '.join(missing)}")


def rows(root: Path, group: str) -> list[dict]:
    path = root / f"{group}.jsonl"
    result = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise BadRelease(f"{path}: line {number} is not JSON: {error.msg}") from None
        if not isinstance(row, dict) or GROUPS[group] not in row:
            raise BadRelease(f"{path}: line {number} has no {GROUPS[group]}")
        result.append(row)
    return result


def group_diff(left_rows: list[dict], right_rows: list[dict], key: str) -> dict:
    left_ids, right_ids = [row[key] for row in left_rows], [row[key] for row in right_rows]
    left, right = {row[key]: row for row in left_rows}, {row[key]: row for row in right_rows}
    return {"base": len(left_rows), "other": len(right_rows),
            "duplicate_ids_base": sorted({i for i in left_ids if left_ids.count(i) > 1}),
            "duplicate_ids_other": sorted({i for i in right_ids if right_ids.count(i) > 1}),
            "ids_only_in_base": sorted(set(left) - set(right)), "ids_only_in_other": sorted(set(right) - set(left)),
            "records_changed": sorted(k for k in left.keys() & right.keys() if left[k] != right[k]),
            "same_order": left_ids == right_ids}


def compare(base: Path, other: Path) -> dict:
    """Full comparison report; raises :class:`BadRelease` for an unreadable input."""
    check_release(base)
    check_release(other)
    a, b = digests(base), digests(other)
    report = {"base": base.as_posix(), "other": other.as_posix(),
              "files": {name: {"base": a.get(name), "other": b.get(name)} for name in sorted(set(a) | set(b))},
              "identical_files": sorted(n for n in a if b.get(n) == a[n]),
              "different_files": sorted(n for n in a if n in b and b[n] != a[n]),
              "only_in_base": sorted(set(a) - set(b)), "only_in_other": sorted(set(b) - set(a)),
              "sha256sums_equal": a["SHA256SUMS"] == b["SHA256SUMS"], "groups": {}}
    for group, key in GROUPS.items():
        report["groups"][group] = group_diff(rows(base, group), rows(other, group), key)
    report["identical"] = not (report["different_files"] or report["only_in_base"] or report["only_in_other"])
    return report


def summary(report: dict) -> dict:
    return {"identical": report["identical"], "sha256sums_equal": report["sha256sums_equal"],
            "files_total": len(report["files"]), "identical_files": len(report["identical_files"]),
            "different_files": report["different_files"], "only_in_base": report["only_in_base"],
            "only_in_other": report["only_in_other"],
            "groups": {group: {k: (len(v) if isinstance(v, list) else v) for k, v in diff.items()}
                       for group, diff in report["groups"].items()}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("--json", type=Path, help="write the full report (every id list) to this file")
    args = parser.parse_args(argv)
    try:
        report = compare(args.base, args.new)
    except (BadRelease, OSError, UnicodeDecodeError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 2
    print(json.dumps(summary(report), indent=1, sort_keys=True))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 0 if report["identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
