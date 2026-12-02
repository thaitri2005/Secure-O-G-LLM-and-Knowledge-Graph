"""WS6 item 22 (addendum R3-15): scripts/build_k1_demo_release.py copies the verified sidecar set of the published
release next to the copied release, touches only the sidecar names, and exits 1 when the set is missing or fails."""
from __future__ import annotations

import contextlib
import importlib.util
import io
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from graph_builder.corpus import sidecars
from test_sidecars import write_release

ROOT = Path(__file__).resolve().parents[1]


def load_script():
    spec = importlib.util.spec_from_file_location("build_k1_demo_release_under_test", ROOT / "scripts/build_k1_demo_release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CopySidecarsTests(unittest.TestCase):
    def setUp(self):
        self.script = load_script()
        self.tmp = Path(tempfile.mkdtemp(prefix="demo-sidecars-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.published = write_release(self.tmp / "exports" / "demo-x" / "releases" / "20261201T000000Z-cccccccccccc")
        self.copy = self.tmp / "k1" / "demo-x"
        shutil.copytree(self.published, self.copy)
        self.source = self.tmp / "data/interim/qa" / self.published.name
        sidecars.write_sidecars(self.published, self.source)  # default registry, standalone path, no corpus
        self.target = self.tmp / "data/interim/qa" / "demo-x"
        self.target.mkdir(parents=True)
        (self.target / "qa-ledger.json").write_bytes(b'{"ledger": "kept"}\n')

    def test_copy_succeeds_verifies_and_keeps_the_ledger(self):
        self.assertIsNone(self.script.copy_sidecars(self.source, self.copy, self.target))
        ok, reason, manifest = sidecars.verify_sidecars(self.copy, self.target)
        self.assertTrue(ok, reason)
        for name in list(manifest["files"]) + [sidecars.MANIFEST_NAME]:
            self.assertEqual((self.target / name).read_bytes(), (self.source / name).read_bytes(), name)
        self.assertIn("provenance_caveats.jsonl", manifest["files"])
        self.assertEqual((self.target / "qa-ledger.json").read_bytes(), b'{"ledger": "kept"}\n')
        self.assertFalse(list(self.target.glob(".sidecars-tmp-*")))

    def test_tampered_sidecar_fails_and_writes_nothing(self):
        path = self.source / "security_metadata.jsonl"
        raw = bytearray(path.read_bytes())
        raw[-2] ^= 0x01
        path.write_bytes(bytes(raw))
        reason = self.script.copy_sidecars(self.source, self.copy, self.target)
        self.assertIn("sha256 differs", reason)
        self.assertEqual(sorted(p.name for p in self.target.iterdir()), ["qa-ledger.json"])

    def test_missing_set_or_other_release_fails(self):
        self.assertIn("no sidecar manifest", self.script.copy_sidecars(self.tmp / "nowhere", self.copy, self.target))
        other = write_release(self.tmp / "other", identity="identity-b")
        self.assertIn("another release", self.script.copy_sidecars(self.source, other, self.target))

    def test_target_inside_the_release_is_refused(self):
        reason = self.script.copy_sidecars(self.source, self.copy, self.copy / "qa")
        self.assertIn("outside K1 releases", reason)
        self.assertFalse((self.copy / "qa").exists())

    def test_main_copies_into_the_default_qa_out_and_exits_1_on_failure(self):
        corpus = self.tmp / "corpus"
        corpus.mkdir()
        (corpus / "catalog.sqlite").write_bytes(b"")
        arguments = ["--raw", str(self.tmp), "--models", str(self.tmp), "--corpus", str(corpus), "--name", "demo-x",
                     "--out", str(self.tmp / "k1" / "demo-y")]
        with mock.patch.object(self.script, "ROOT", self.tmp), mock.patch.object(self.script, "corpus_command"), \
                mock.patch("graph_builder.publication.current_release", return_value=self.published), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.script.main(arguments), 0)
            ok, reason, _ = sidecars.verify_sidecars(self.tmp / "k1" / "demo-y", self.target)
            self.assertTrue(ok, reason)
            (self.source / sidecars.MANIFEST_NAME).unlink()
            with contextlib.redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(self.script.main(arguments + ["--qa-out", str(self.tmp / "elsewhere")]), 1)
            self.assertIn("sidecars not copied", stderr.getvalue())
            self.assertFalse((self.tmp / "elsewhere").exists())


if __name__ == "__main__":
    unittest.main()
