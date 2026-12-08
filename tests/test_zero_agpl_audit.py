"""Fresh-process reader blocking and audited difference semantics."""
import unittest
from textwrap import dedent

from pathlib import Path
import subprocess
import sys

from scripts.run_zero_agpl_audit import cell_changes, metric_delta

ROOT = Path(__file__).resolve().parents[1]


class ReaderAuditTests(unittest.TestCase):

    def test_blocker_in_fresh_python_rejects_both_roots_and_descendants(self):
        code = """
    from importlib import import_module
    from scripts.run_zero_agpl_audit import block_readers
    assert block_readers() == ['fitz', 'pymupdf']
    for name in ('fitz', 'pymupdf'):
        try:
            import_module(name + '.utils')
        except ModuleNotFoundError as error:
            assert error.name == name
        else:
            raise AssertionError(name)
    import pypdfium2
    """
        completed = subprocess.run([sys.executable, "-c", dedent(code)], cwd=ROOT, capture_output=True, text=True)
        assert completed.returncode == 0, completed.stderr


    def test_cell_changes_distinguish_empty_missing_and_value_changes(self):
        assert cell_changes([["a", "", "x"], ["b"]], [["z", ""], ["b", None]]) == [
            {"row": 0, "column": 0, "base": "a", "pdfium": "z"},
            {"row": 0, "column": 2, "base": "x"},
            {"row": 1, "column": 1, "pdfium": None},
        ]


    def test_metric_deltas_are_exact_and_unmeasured_is_null(self):
        rate = lambda n, d: dict(numerator=n, denominator=d)
        delta = metric_delta({"grid": rate(1, 3), "forms": rate(0, 0)}, {"grid": rate(1, 2)})
        assert delta["grid"]["delta_exact"] == "1/6"
        assert delta["forms"]["delta_exact"] is None
