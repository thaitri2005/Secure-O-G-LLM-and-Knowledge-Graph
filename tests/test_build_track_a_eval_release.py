"""WS1 eval-release builder (design 2.6.1) with a patched subprocess.run: no corpus command runs, nothing is converted.
Everything is written to a TemporaryDirectory outside the repository."""
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("build_track_a_eval_release", ROOT / "scripts/build_track_a_eval_release.py")
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)


class EvalReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = self.base = Path(self.tmp.name)
        self.raw = base / "raw"
        self.raw.mkdir()
        sources = {}
        for key, name, purposes, demo in [("a", "x_appx_32_y.pdf", ["gold"], False), ("b", "x_appx_02_y.pdf", ["rbac_holdout"], False),
                                          ("c", "demo.pdf", ["gold"], True), ("d", "x_appx_71_y.pdf", ["rbac_holdout"], False)]:
            data = b"%PDF-1.4 " + (name if key != "d" else "x_appx_02_y.pdf").encode()
            (self.raw / name).write_bytes(data)
            sources[key] = {"original_name": name, "sha256": hashlib.sha256(data).hexdigest(), "purposes": purposes,
                            "in_demo_release": demo, "local_pdf": f"data/raw/{name}"}
        self.gold = base / "gold.json"
        self.gold.write_text(json.dumps({"sources": sources}), encoding="utf-8")
        self.published = base / "corpus/exports/eval/20261130T000000Z-abc"
        self.published.mkdir(parents=True)
        (self.published / "manifest.json").write_text("{}", encoding="utf-8")
        self.calls = []
        publication = types.ModuleType("graph_builder.publication")
        publication.current_release = lambda folder: self.published
        self.patches = [mock.patch.object(tool.subprocess, "run", side_effect=self.fake_run),
                        mock.patch.dict(sys.modules, {"graph_builder.publication": publication})]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)

    def fake_run(self, command, **kwargs):
        self.calls.append(command[3])
        return mock.Mock(returncode=0)

    def run_tool(self, *extra, out=None):
        out = out or self.base / "k1-eval/eval"
        argv = ["--gold", str(self.gold), "--raw", str(self.raw), "--models", str(self.base / "models"),
                "--corpus", str(self.base / "corpus"), "--name", "eval", "--out", str(out), *extra]
        stderr = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
            code = tool.main(argv)
        return code, stderr.getvalue()

    def test_command_sequence_and_k1_config(self):
        code, _ = self.run_tool()
        self.assertEqual(code, 0)
        self.assertEqual(self.calls, ["init", "add", "process", "k1"])
        k1 = [c for c in tool.subprocess.run.call_args_list if c.args[0][3] == "k1"][0].args[0]
        self.assertIn(str(ROOT / "configs/corpus/k1.json"), k1)
        added = [c.args[0] for c in tool.subprocess.run.call_args_list if c.args[0][3] == "add"]
        self.assertTrue(added[0][5].endswith("x_appx_32_y.pdf"))  # the demo source is not added
        self.assertTrue((self.base / "k1-eval/eval/manifest.json").is_file())

    def test_rbac_holdout_selects_only_those_sources_once(self):
        code, _ = self.run_tool("--purpose", "rbac_holdout")
        self.assertEqual(code, 0)
        added = [c.args[0][5] for c in tool.subprocess.run.call_args_list if c.args[0][3] == "add"]
        self.assertEqual(len(added), 1)  # appx 02 and its byte duplicate appx 71: added once, lowest number
        self.assertTrue(added[0].endswith("x_appx_02_y.pdf"))

    def test_missing_pdf_and_sha_mismatch_name_the_file(self):
        (self.raw / "x_appx_32_y.pdf").write_bytes(b"changed")
        code, err = self.run_tool()
        self.assertEqual(code, 1)
        self.assertIn("x_appx_32_y.pdf", err)
        self.assertIn("sha256", err)
        (self.raw / "x_appx_32_y.pdf").unlink()
        code, err = self.run_tool()
        self.assertEqual(code, 1)
        self.assertIn("x_appx_32_y.pdf: source PDF not found", err)
        self.assertEqual(self.calls, [])  # nothing ran

    def test_no_overwrite_without_replace_and_backup_with_replace(self):
        out = self.base / "k1-eval/eval"
        out.mkdir(parents=True)
        (out / "old.txt").write_text("old", encoding="utf-8")
        code, err = self.run_tool(out=out)
        self.assertEqual(code, 1)
        self.assertIn("--replace", err)
        self.assertEqual(self.calls, [])
        backups = []
        with mock.patch.object(tool, "backup", side_effect=lambda o, n: backups.append(o) or self.base / "bk"):
            code, _ = self.run_tool("--replace", out=out)
        self.assertEqual(code, 0)
        self.assertEqual(backups, [out])
        self.assertFalse((out / "old.txt").exists())

    def test_refuses_the_demo_release_folder(self):
        code, err = self.run_tool(out=ROOT / "data/interim/k1/eval-should-not-exist")
        self.assertEqual(code, 1)
        self.assertIn("data/interim/k1/", err)
        self.assertFalse((ROOT / "data/interim/k1/eval-should-not-exist").exists())

    def test_backup_writes_sha256sums(self):
        folder = self.base / "src"
        folder.mkdir()
        (folder / "a.txt").write_text("a", encoding="utf-8")
        with mock.patch.object(tool, "ROOT", self.base):
            target = tool.backup(folder, "eval")
        sums = (target / "BACKUP_SHA256SUMS").read_text(encoding="utf-8")
        self.assertIn(hashlib.sha256(b"a").hexdigest() + "  a.txt", sums)

    def test_failed_step_exits_1(self):
        def failing(command, **kwargs):
            if command[3] == "process":
                raise tool.subprocess.CalledProcessError(3, command)
            return mock.Mock(returncode=0)

        with mock.patch.object(tool.subprocess, "run", side_effect=failing):
            code, err = self.run_tool()
        self.assertEqual(code, 1)
        self.assertIn("corpus step process failed", err)


if __name__ == "__main__":
    unittest.main()
