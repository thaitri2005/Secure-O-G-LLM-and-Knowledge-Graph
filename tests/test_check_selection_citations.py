"""Scope and token regressions for the selection citation verifier."""
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.check_selection_citations import ROOT, check, cited_lines, main


class CitationTests(unittest.TestCase):

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory()))

    def test_track_a_documents_cite_repository_evidence(self):
        for name in ("SELECTION_RATIONALE_AND_LICENSES.md", "EXTRACTION_AND_EVALUATION_EVIDENCE.md",
                     "CROSS_TRACK_ENTERPRISE_BENCHMARKS.md"):
            with self.subTest(document=name):
                document = ROOT / "docs/tracks/A-ingestion" / name
                self.assertEqual(check(document)["problems"], [])
                for line, _, citations in cited_lines(document.read_text(encoding="utf-8")):
                    for citation in citations:
                        self.assertNotIn("data/interim/", citation.replace("\\", "/"), f"{name}:{line}")

    def test_cited_prose_tables_and_log_entries(self):
        tmp_path = self.workspace
        evidence = tmp_path / "source.md"
        evidence.write_text('**A-F01 run**\n1,474 chunks, Apache-2.0 and "First reader".\n'
                            '**A-F02 run**\n12.9%, BSD-3-Clause\n', encoding="utf-8")
        doc = tmp_path / "report.md"
        doc.write_text('# 7. Scope\n\n1. 1474 chunks. [src: source.md#A-F01]\n'
                       '"First reader" uses `apache-2.0`. [src: `source.md:2`]\n\n'
                       '| Result | Source |\n|---|---|\n| 12.9% BSD-3-Clause | `source.md:3-4` |\n\n'
                       '~~~python\nprint(555)\n~~~\n', encoding="utf-8")
        report = check(doc, tmp_path)
        assert report == {"numbers": 2, "strings": 3, "lines": 3, "problems": []}
        doc.write_text("987 missing\n", encoding="utf-8")
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main([str(doc)]), 1)
        self.assertIn("problems: 1", output.getvalue())


    def test_missing_values_cannot_borrow_another_scope(self):
        tmp_path = self.workspace
        (tmp_path / "source.md").write_text("**A-F01 run**\n17.5 and MPL-2.0 in the commit\n**A-F02 run**\n"
                                           "7.5 and Apache-2.0\n", encoding="utf-8")
        doc = tmp_path / "report.md"
        doc.write_text("7.5 and Apache-2.0 [src: source.md#A-F01]\n"
                       "BSD-3-Clause\nMIT [src: source.md#A-F01]\n7.5 [src: source.md:4; missing.md]\n"
                       "[src: ../outside.md]\n", encoding="utf-8")
        problems = check(doc, tmp_path)["problems"]
        assert len(problems) == 6
        assert "number '7.5'" in problems[0]
        assert "Apache-2.0" in problems[1]
        assert "BSD-3-Clause" in problems[2]
        assert "MIT" in problems[3]
        assert "missing.md" in problems[4]
        assert "invalid repository citation" in problems[5]
