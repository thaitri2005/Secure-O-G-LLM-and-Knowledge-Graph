"""WS5 licence audit (design 6) with patched distribution metadata: no real package, cache or model file is read."""
from email.message import Message
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("audit_track_a_licenses", ROOT / "scripts/audit_track_a_licenses.py")
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)

LOCK = """# generated lock
PyMuPDF==1.28.2
pypdfium2==5.14.0  # pdfium binding
pywin32==312 ; sys_platform == "win32"
-r extra.txt
docling_core==2.103.1

loose-package>=1.0
"""


class FakeDistribution:
    def __init__(self, name, version, location, *, expression=None, license_text=None, classifiers=()):
        self.version = version
        self.metadata = Message()
        self.metadata["Name"] = name
        if expression:
            self.metadata["License-Expression"] = expression
        if license_text:
            self.metadata["License"] = license_text
        for classifier in classifiers:
            self.metadata["Classifier"] = classifier
        self._location = location

    def locate_file(self, path):
        return Path(self._location) / path


def kind(path):
    return "system Python site-packages" if "system" in str(path) else "interpreter venv"


def no_spec(_name):
    return None


class LockParsingTests(unittest.TestCase):
    def test_pins_markers_comments_and_normalized_names(self):
        pins = tool.parse_lock(LOCK)
        self.assertEqual(pins["pymupdf"]["version"], "1.28.2")
        self.assertEqual(pins["pypdfium2"]["version"], "5.14.0")
        self.assertEqual(pins["pywin32"], {"name": "pywin32", "line": 4, "version": "312", "specifier": "==312",
                                           "marker": 'sys_platform == "win32"'})
        self.assertEqual(pins["docling-core"]["version"], "2.103.1")
        self.assertIsNone(pins["loose-package"]["version"])
        self.assertEqual(pins["loose-package"]["specifier"], ">=1.0")
        self.assertNotIn("-r", " ".join(pins))
        self.assertEqual(len(pins), 5)


class PackageRowTests(unittest.TestCase):
    def rows(self, distributions, names=("PyMuPDF",)):
        return tool.package_rows(names, distributions, tool.parse_lock(LOCK), kind=kind, find_spec=no_spec)

    def test_version_drift_is_flagged_with_the_real_location(self):
        (row,) = self.rows([FakeDistribution("PyMuPDF", "2.0", "/system/site-packages",
                                             license_text="Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License")])
        self.assertEqual((row["status"], row["version"], row["lock_pin"]), ("installed", "2.0", "1.28.2"))
        self.assertEqual(row["location_kind"], "system Python site-packages")
        self.assertIn("version_differs_from_lock", row["flags"])
        self.assertIn("copyleft_licence", row["flags"])
        self.assertEqual(row["licence_source"], "License")

    def test_same_version_has_no_drift_flag(self):
        (row,) = self.rows([FakeDistribution("pypdfium2", "5.14.0", "/venv", license_text="BSD-3-Clause, Apache-2.0")],
                           names=("pypdfium2",))
        self.assertEqual(row["flags"], [])

    def test_missing_package_is_not_installed(self):
        (row,) = self.rows([], names=("camelot-py",))
        self.assertEqual(row["status"], "NOT INSTALLED")
        self.assertEqual(row["licence"], "UNKNOWN")
        self.assertIsNone(row["version"])
        self.assertEqual(row["flags"], ["not_in_lock"])

    def test_licence_from_classifier_only(self):
        (row,) = self.rows([FakeDistribution("vietocr", "0.3.13", "/venv",
                                             classifiers=["License :: OSI Approved :: MIT License",
                                                          "Programming Language :: Python :: 3"])], names=("vietocr",))
        self.assertEqual(row["licence"], "MIT License")
        self.assertEqual(row["licence_source"], "Classifier")
        self.assertEqual(row["license_classifiers"], ["License :: OSI Approved :: MIT License"])

    def test_expression_wins_and_long_text_is_not_copied(self):
        meta = tool.licence_of(FakeDistribution("x", "1", "/v", expression="MIT", license_text="line\n" * 50).metadata)
        self.assertEqual((meta["licence"], meta["licence_source"]), ("MIT", "License-Expression"))
        self.assertTrue(meta["license_field"].startswith("<long text"))
        meta = tool.licence_of(FakeDistribution("x", "1", "/v", license_text="UNKNOWN").metadata)
        self.assertEqual((meta["licence"], meta["licence_source"]), ("UNKNOWN", None))

    def test_first_copy_is_reported_and_others_are_listed(self):
        (row,) = self.rows([FakeDistribution("onnxruntime", "1.24.4", "/venv", license_text="MIT License"),
                            FakeDistribution("onnxruntime", "1.31.1", "/system/site-packages", license_text="MIT License")],
                           names=("onnxruntime",))
        self.assertEqual(row["version"], "1.24.4")
        self.assertEqual([c["version"] for c in row["other_copies"]], ["1.31.1"])
        self.assertEqual(row["flags"], ["not_in_lock", "multiple_copies"])

    def test_lgpl_is_flagged_but_mit_is_not(self):
        self.assertTrue(tool.COPYLEFT.search("GNU Lesser General Public License v3 (LGPLv3)"))
        self.assertTrue(tool.COPYLEFT.search("AGPL-3.0-only"))
        self.assertIsNone(tool.COPYLEFT.search("MIT; Apache-2.0; BSD-3-Clause"))


class ModelFileTests(unittest.TestCase):
    def test_vietocr_licence_comes_from_the_code_comment(self):
        source = "x = 1\n# Published VietOCR files, pinned by digest (Apache-2.0, https://github.com/pbcquoc/vietocr).\n"
        found = tool.vietocr_comment(source, "src/ocr_engines.py")
        self.assertEqual(found["licence"], "Apache-2.0")
        self.assertEqual(found["licence_source"], "code comment src/ocr_engines.py:2 (not package metadata)")
        self.assertEqual(tool.vietocr_comment("no comment here", "a.py")["licence"], "UNKNOWN")

    def test_model_folder_rows_and_pinned_digest(self):
        with tempfile.TemporaryDirectory() as folder:
            models = Path(folder)
            (models / "vietocr").mkdir()
            (models / "RapidOcr").mkdir()
            (models / "vietocr/w.pth").write_bytes(b"weights")
            (models / "RapidOcr/det.onnx").write_bytes(b"onnx")
            (models / "craft.pth").write_bytes(b"pth")
            comment = {"licence": "Apache-2.0", "licence_source": "comment", "licence_url": None}
            rows = {Path(r["path"]).name: r for r in tool.ocr_model_rows(models, comment, {"w.pth": "0" * 64})}
        self.assertEqual(rows["w.pth"]["licence"], "Apache-2.0")
        self.assertIs(rows["w.pth"]["matches_pinned_sha256"], False)
        self.assertEqual(rows["det.onnx"]["licence"], "UNKNOWN")
        self.assertEqual(rows["craft.pth"]["engine"], "easyocr")
        self.assertEqual(rows["craft.pth"]["licence"], "UNKNOWN")

    def test_missing_model_folder_is_not_found(self):
        with tempfile.TemporaryDirectory() as folder:
            rows = tool.ocr_model_rows(Path(folder) / "absent", {}, {})
        self.assertEqual((rows[0]["status"], rows[0]["licence"]), ("NOT FOUND", "UNKNOWN"))

    def test_docling_weights_from_cached_model_card_else_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder)
            snap = cache / "models--docling-project--layout/snapshots/abc"
            snap.mkdir(parents=True)
            (snap / "README.md").write_text("---\nlicense: apache-2.0\n---\n# card\n", encoding="utf-8")
            (snap / "model.safetensors").write_bytes(b"w")
            bare = cache / "models--ds4sd--other/snapshots/def"
            bare.mkdir(parents=True)
            (bare / "README.md").write_text("# no front matter\nlicense: mit\n", encoding="utf-8")
            (cache / "models--someone--unrelated/snapshots/x").mkdir(parents=True)
            rows = {r["repository"]: r for r in tool.docling_weight_rows(cache)}
            empty = tool.docling_weight_rows(cache / "none")
        self.assertEqual(set(rows), {"docling-project/layout", "ds4sd/other"})
        self.assertEqual(rows["docling-project/layout"]["licence"], "apache-2.0")
        self.assertEqual(rows["docling-project/layout"]["weights"], [{"file": "model.safetensors", "bytes": 1}])
        self.assertEqual(rows["ds4sd/other"]["licence"], "UNKNOWN")
        self.assertEqual((empty[0]["status"], empty[0]["licence"]), ("NOT FOUND", "UNKNOWN"))


class LocationTests(unittest.TestCase):
    def test_layers_are_told_apart(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            repo, venv, system = base / "repo", base / "repo/venvs/docling", base / "python312"
            for path in (repo / ".venv/Lib/site-packages", venv / "Lib/site-packages", system / "Lib/site-packages"):
                path.mkdir(parents=True)
            args = dict(repo=repo, prefix=str(venv), base_prefix=str(system))
            self.assertEqual(tool.location_kind(repo / ".venv/Lib/site-packages", **args), "main .venv")
            self.assertEqual(tool.location_kind(venv / "Lib/site-packages", **args), "interpreter venv")
            self.assertEqual(tool.location_kind(system / "Lib/site-packages", **args), "system Python site-packages")
            self.assertEqual(tool.location_kind(base / "elsewhere", **args), "other")


class CliTests(unittest.TestCase):
    def test_writes_json_to_out_and_stdout(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            lock = base / "lock.txt"
            lock.write_text(LOCK, encoding="utf-8")
            out = base / "nested/licences.json"
            buffer = io.StringIO()
            with mock.patch.object(tool.importlib.metadata, "distributions", return_value=[]), \
                    mock.patch("sys.stdout", buffer):
                code = tool.main(["--out", str(out), "--lock", str(lock), "--models", str(base / "models"),
                                  "--hf-cache", str(base / "hf")])
            report = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buffer.getvalue()), report)
        self.assertEqual(report["schema_version"], tool.SCHEMA_VERSION)
        self.assertEqual({r["status"] for r in report["packages"]}, {"NOT INSTALLED"})
        self.assertEqual(len(report["packages"]), len(tool.PACKAGES))
        self.assertEqual(report["lock_file"]["pins"], 5)


if __name__ == "__main__":
    unittest.main()
