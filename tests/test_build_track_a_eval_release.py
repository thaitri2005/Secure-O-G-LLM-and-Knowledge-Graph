"""Evaluate the release builder with simulated corpus commands and catalog state.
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
        (self.published / "SHA256SUMS").write_text(f"{tool.sha256_file(self.published / 'manifest.json')}  manifest.json\n",
                                                    encoding="utf-8")
        self.calls = []
        self.registered, self.completed = set(), set()
        publication = types.ModuleType("graph_builder.publication")
        publication.current_release = lambda folder: self.published
        self.patches = [mock.patch.object(tool.subprocess, "run", side_effect=self.fake_run),
                        mock.patch.object(tool, "process_one", side_effect=self.fake_process),
                        mock.patch.object(tool, "CatalogState",
                                          return_value=types.SimpleNamespace(fingerprint="test-config", lookup=self.lookup)),
                        mock.patch.dict(sys.modules, {"graph_builder.publication": publication})]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)

    def fake_run(self, command, **kwargs):
        self.calls.append(command[3])
        if command[3] == "init":
            folder = Path(command[4])
            (folder / "catalog.sqlite").touch()
            (folder / "config.json").write_text("{}", encoding="utf-8")
        elif command[3] == "add":
            self.registered.add(Path(command[5]).stem)
        return mock.Mock(returncode=0)

    def lookup(self, doc_id, digest):
        return ({"pages": 1} if doc_id in self.registered else None, doc_id in self.completed, "pending")

    def fake_process(self, corpus, models, doc_id, timeout):
        self.calls.append("process")
        self.completed.add(doc_id)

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
        self.assertEqual(k1[k1.index("--only") + 1:], ["x_appx_32_y"])
        added = [c.args[0] for c in tool.subprocess.run.call_args_list if c.args[0][3] == "add"]
        self.assertTrue(added[0][5].endswith("x_appx_32_y.pdf"))  # the demo source is not added
        self.assertTrue((self.base / "k1-eval/eval/manifest.json").is_file())
        self.assertIn("  eval_build_manifest.json", (self.base / "k1-eval/eval/SHA256SUMS").read_text())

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
        with mock.patch.object(tool, "process_one", side_effect=tool.ReleaseError("corpus step process failed with exit 3")):
            code, err = self.run_tool()
        self.assertEqual(code, 1)
        self.assertIn("0/1 documents complete", err)
        row, = self.read_manifest()["documents"]
        self.assertIn("corpus step process failed", row["error_detail"])

    def read_manifest(self):
        return json.loads((self.base / "corpus/eval_build_manifest.json").read_text(encoding="utf-8"))

    def eight_sources(self):
        sources = {}
        for index, key in enumerate(["eowr_78_32", *(f"small_{i}" for i in range(7))]):
            name = f"{key}.pdf"
            data = b"a" * (100 if index == 0 else index)
            (self.raw / name).write_bytes(data)
            sources[key] = {"original_name": name, "sha256": hashlib.sha256(data).hexdigest(),
                            "purposes": ["gold"], "local_pdf": name}
        self.gold.write_text(json.dumps({"sources": sources}), encoding="utf-8")

    def test_size_then_key_schedule(self):
        self.eight_sources()
        selected = tool.select_sources(json.loads(self.gold.read_bytes()), "gold")
        rows = tool.ordered_pdfs(selected, self.raw, False)
        self.assertEqual([row[0] for row in rows], [*(f"small_{i}" for i in range(7)), "eowr_78_32"])

    def test_timeout_isolated_and_strict_all_rejects_partial_export(self):
        self.eight_sources()
        def convert(corpus, models, doc_id, timeout):
            self.assertEqual(timeout, 9)
            if doc_id == "eowr_78_32":
                raise tool.subprocess.TimeoutExpired("process", timeout)
            self.fake_process(corpus, models, doc_id, timeout)

        manifest = self.base / "reports/run.json"
        with mock.patch.object(tool, "process_one", side_effect=convert):
            self.assertEqual(self.run_tool("--per-doc-timeout", "9", "--manifest-out", str(manifest))[0], 0)
            rows = self.read_manifest()["documents"]
            self.assertEqual([row["status"] for row in rows], ["ok"] * 7 + ["timeout"])
            self.assertEqual(json.loads(manifest.read_bytes()), self.read_manifest())
            self.assertEqual(json.loads((self.base / "k1-eval/eval/eval_build_manifest.json").read_bytes()),
                             self.read_manifest())
            command = tool.subprocess.run.call_args.args[0]
            self.assertEqual(command[command.index("--only") + 1:], [f"small_{i}" for i in range(7)])
            self.calls.clear()
            code, stderr = self.run_tool("--per-doc-timeout", "9", "--strict-all", out=self.base / "strict")
            self.assertEqual(code, 1)
            self.assertIn("7/8 documents complete", stderr)
            self.assertNotIn("k1", self.calls)

    def test_export_only_reuses_completed_document(self):
        self.assertEqual(self.run_tool()[0], 0)
        self.calls.clear()
        self.assertEqual(self.run_tool("--export-only", out=self.base / "other")[0], 0)
        self.assertEqual(self.calls, ["k1"])
        row, = self.read_manifest()["documents"]
        self.assertEqual(row["status"], "cached_ok")
        self.assertIsInstance(row["conversion_seconds"], float)


if __name__ == "__main__":
    unittest.main()
