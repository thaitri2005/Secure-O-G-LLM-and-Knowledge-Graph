"""scripts/compare_k1_releases.py on synthetic release folders: identical, changed record, reordered rows, bad input."""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("compare_k1_releases", ROOT / "scripts/compare_k1_releases.py")
compare_k1_releases = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compare_k1_releases)

FID = "f" + "1" * 16


def write_release(root: Path, chunks: list[dict] | None = None) -> Path:
    """A minimal release: manifest, six JSONL groups, one text file and SHA256SUMS over all of them."""
    root.mkdir(parents=True)
    chunks = chunks if chunks is not None else [{"chunk_id": f"{FID}:s1:c0", "text": "a"},
                                               {"chunk_id": f"{FID}:s1:c1", "text": "b"}]
    groups = {"files": [{"file_id": FID}], "pages": [{"page_id": f"{FID}:p1"}], "tables": [], "forms": [],
              "parents": [{"parent_id": f"{FID}:s1"}], "chunks": chunks}
    for group, rows in groups.items():
        (root / f"{group}.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    (root / "text").mkdir()
    (root / "text" / f"{FID}.txt").write_text("\n\n".join(c["text"] for c in chunks), encoding="utf-8")
    (root / "manifest.json").write_text(json.dumps({"identity": "x"}) + "\n", encoding="utf-8")
    names = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
    (root / "SHA256SUMS").write_text("".join(f"{hashlib.sha256((root / n).read_bytes()).hexdigest()}  {n}\n"
                                             for n in names), encoding="utf-8")
    return root


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = compare_k1_releases.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CompareReleasesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_identical_releases_exit_0_and_write_the_full_report(self):
        base, other = write_release(self.root / "a"), write_release(self.root / "b")
        out = self.root / "report.json"
        code, stdout, _ = run(str(base), str(other), "--json", str(out))
        self.assertEqual(code, 0)
        printed = json.loads(stdout)
        self.assertTrue(printed["identical"])
        self.assertTrue(printed["sha256sums_equal"])
        self.assertEqual(printed["identical_files"], printed["files_total"])
        report = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(report["groups"]["chunks"]["records_changed"], [])
        self.assertTrue(all(g["same_order"] for g in report["groups"].values()))

    def test_one_changed_record_exits_1_and_names_the_id(self):
        base = write_release(self.root / "a")
        other = write_release(self.root / "b", [{"chunk_id": f"{FID}:s1:c0", "text": "a"},
                                                {"chunk_id": f"{FID}:s1:c1", "text": "B"}])
        report = compare_k1_releases.compare(base, other)
        self.assertFalse(report["identical"])
        self.assertIn("chunks.jsonl", report["different_files"])
        self.assertFalse(report["sha256sums_equal"])
        self.assertEqual(report["groups"]["chunks"]["records_changed"], [f"{FID}:s1:c1"])
        self.assertEqual(report["groups"]["chunks"]["ids_only_in_base"], [])
        self.assertEqual(run(str(base), str(other))[0], 1)

    def test_reordered_rows_are_a_difference_with_same_records(self):
        rows = [{"chunk_id": f"{FID}:s1:c0", "text": "a"}, {"chunk_id": f"{FID}:s1:c1", "text": "b"}]
        base = write_release(self.root / "a", rows)
        other = write_release(self.root / "b", list(reversed(rows)))
        report = compare_k1_releases.compare(base, other)
        self.assertFalse(report["identical"])
        chunks = report["groups"]["chunks"]
        self.assertEqual((chunks["records_changed"], chunks["same_order"]), ([], False))

    def test_added_and_removed_ids(self):
        base = write_release(self.root / "a")
        other = write_release(self.root / "b", [{"chunk_id": f"{FID}:s1:c0", "text": "a"},
                                                {"chunk_id": f"{FID}:s1:c2", "text": "b"}])
        chunks = compare_k1_releases.compare(base, other)["groups"]["chunks"]
        self.assertEqual(chunks["ids_only_in_base"], [f"{FID}:s1:c1"])
        self.assertEqual(chunks["ids_only_in_other"], [f"{FID}:s1:c2"])

    def test_missing_required_file_or_bad_jsonl_exits_2(self):
        base, other = write_release(self.root / "a"), write_release(self.root / "b")
        (other / "forms.jsonl").unlink()
        code, _, stderr = run(str(base), str(other))
        self.assertEqual(code, 2)
        self.assertIn("forms.jsonl", stderr)
        broken = write_release(self.root / "c")
        (broken / "chunks.jsonl").write_text("{not json\n", encoding="utf-8")
        code, _, stderr = run(str(base), str(broken))
        self.assertEqual(code, 2)
        self.assertIn("line 1", stderr)
        self.assertEqual(run(str(base), str(self.root / "absent"))[0], 2)

    def test_extra_file_on_one_side_is_a_difference(self):
        base, other = write_release(self.root / "a"), write_release(self.root / "b")
        (other / "extra.txt").write_text("x", encoding="utf-8")
        report = compare_k1_releases.compare(base, other)
        self.assertEqual(report["only_in_other"], ["extra.txt"])
        self.assertFalse(report["identical"])


if __name__ == "__main__":
    unittest.main()
