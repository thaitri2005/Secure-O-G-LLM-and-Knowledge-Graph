"""WS4 wiring of the metadata sidecars into the corpus command line (k1 hook and the standalone sidecars command)."""
from __future__ import annotations

import contextlib
import io
import json
import logging
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from graph_builder.corpus.__main__ import main
from graph_builder.corpus.sidecars import MANIFEST_NAME, verify_sidecars
from test_offline_and_templates import BuildCase, HEADER_PAGE, WEATHER_PAGE

ROOT = Path(__file__).resolve().parents[1]
K1_CONFIG = ROOT / "configs/corpus/k1.json"


class SidecarCommandLineTests(BuildCase):
    def setUp(self):
        super().setUp()
        self.add("w9_dailyreport", [HEADER_PAGE, WEATHER_PAGE])
        previous = Path.cwd()
        os.chdir(self.root)  # the default sidecar folder is cwd-relative, like qa
        self.addCleanup(os.chdir, previous)
        self.addCleanup(self.close_log_handlers)

    @staticmethod
    def close_log_handlers():
        root = logging.getLogger()
        for handler in [h for h in root.handlers if getattr(h, "corpus_cli", False)]:
            root.removeHandler(handler)
            handler.close()

    def run_cli(self, *arguments: str) -> tuple[int, list[str], dict | None]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = main(list(arguments))
        lines = stdout.getvalue().splitlines()
        payload = next((json.loads(line[line.index("{"):]) for line in reversed(lines) if "{" in line), None)
        return code, lines, payload

    def k1(self, *extra: str) -> tuple[int, list[str], dict | None]:
        return self.run_cli("k1", str(self.corpus.root), "--name", "one", "--models", "models",
                            "--k1-config", str(K1_CONFIG), *extra)

    def test_k1_writes_sidecars_into_the_cwd_relative_default(self):
        code, _, result = self.k1()
        self.assertEqual(code, 0)
        release = Path(result["export"])
        out = Path("data/interim/qa") / release.name
        self.assertEqual(Path(result["sidecars"]["out"]), out)
        self.assertEqual(result["sidecars"]["status"], "pass")
        self.assertTrue((self.root / out / MANIFEST_NAME).is_file())
        self.assertEqual(set(result["sidecars"]["rows"]), {"security_metadata.jsonl", "template_decisions.json",
                                                           "provenance_caveats.jsonl"})
        ok, reason, manifest = verify_sidecars(release, self.root / out)
        self.assertTrue(ok, reason)
        self.assertEqual(manifest["inputs"]["export_findings"], "evaluated")
        decisions = json.loads((self.root / out / "template_decisions.json").read_text(encoding="utf-8"))
        self.assertEqual(decisions["status"], "evaluated")
        self.assertEqual(len(decisions["documents"]), 1)
        self.assertFalse(any(p.name == MANIFEST_NAME for p in release.rglob("*")))  # nothing written into the release

    def test_no_sidecars_writes_none(self):
        code, _, result = self.k1("--no-sidecars")
        self.assertEqual(code, 0)
        self.assertNotIn("sidecars", result)
        self.assertFalse((self.root / "data/interim/qa").exists())

    def test_standalone_with_and_without_corpus(self):
        _, _, built = self.k1("--no-sidecars")
        release = built["export"]
        for label, extra in (("with", [str(self.corpus.root)]), ("without", [])):
            out = self.root / f"standalone-{label}"
            code, _, result = self.run_cli("sidecars", *extra, "--release", release, "--out", str(out))
            self.assertEqual((code, result["status"]), (0, "pass"), label)
            self.assertEqual(set(result["rows"]), {"security_metadata.jsonl", "provenance_caveats.jsonl"})  # template_decisions is k1-path only
            self.assertEqual(result["inputs"]["export_findings"], "not_evaluated: standalone run")
            ok, reason, _ = verify_sidecars(Path(release), out)
            self.assertTrue(ok, reason)
        self.assertFalse((self.corpus.root / "logs").exists() and any(
            p.name.startswith("sidecars-") for p in (self.corpus.root / "logs").iterdir()))

    def test_emitter_failure_keeps_the_release_and_exits_1(self):
        with patch("graph_builder.corpus.access_control.sidecar_emitter", side_effect=RuntimeError("boom")):
            code, lines, result = self.k1()
        self.assertEqual(code, 1)
        self.assertEqual((result["sidecars"]["status"], result["sidecars"]["code"]), ("failed", "emitter_failed"))
        self.assertTrue((Path(result["export"]) / "SHA256SUMS").is_file())
        errors = [line for line in lines if "sidecars failed:" in line]
        self.assertEqual(len(errors), 1)
        self.assertNotIn("{", errors[0])
        self.assertFalse((self.root / "data/interim/qa" / Path(result["export"]).name / MANIFEST_NAME).exists())

    def test_out_dir_inside_a_release_is_refused(self):
        _, _, built = self.k1("--no-sidecars")
        release = Path(built["export"])
        code, _, result = self.run_cli("sidecars", "--release", str(release), "--out", str(release / "sub"))
        self.assertEqual((code, result["status"], result["code"]), (1, "failed", "out_inside_release"))
        self.assertFalse((release / "sub").exists())

    def test_offline_result_key_only_when_the_guard_is_active(self):
        _, _, built = self.k1("--no-sidecars")
        out = self.root / "s"
        _, _, plain = self.run_cli("sidecars", "--release", built["export"], "--out", str(out))
        self.assertNotIn("offline", plain)
        _, _, guarded = self.run_cli("sidecars", "--release", built["export"], "--out", str(out), "--offline")
        self.assertTrue(guarded["offline"]["active"])
        self.assertEqual({entry["status"] for entry in guarded["offline"]["paths"]}, {"outside_repository"})


if __name__ == "__main__":
    unittest.main()
