"""Local API, checkpoint, source independence and capacity contracts."""
import ast
from base64 import b64decode
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from graph_builder.corpus import eval_gold, judge_runner
from scripts import run_track_a_judge as cli
from scripts.project_track_a_scale_reliability import capacity, prevalence


class JudgeAndScaleTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory()))

    def test_local_multimodal_retry_and_resume(self):
        from pypdf import PdfWriter

        pdf = self.workspace / "fixture.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=240)
        writer.write(pdf)
        requests = []
        responses = [429, 200, 503, 503, 200]

        class Stub(BaseHTTPRequestHandler):
            def do_POST(self):
                requests.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                code = responses.pop(0)
                self.send_response(code)
                self.send_header("Retry-After", "0")
                self.end_headers()
                if code == 200:
                    answer = {"verdict": "ok", "rationale": "Visible content agrees."}
                    self.wfile.write(json.dumps({"choices": [{"message": {"content": json.dumps(answer)}}]}).encode())

            def log_message(self, *args):
                return

        gold = {"name": "fixture", "_sha256": "a" * 64, "cases": [{"case_id": "first"}, {"case_id": "second"}]}
        release = SimpleNamespace(identity="fixture-release", sha256sums_sha256="b" * 64,
                                  validator=lambda: {"status": "pass"})
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Stub))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        journal, output = (self.workspace / name for name in ("checkpoint.jsonl", "verdicts.json"))
        args = ["--backend", "openai_vlm", "--base-url", f"http://127.0.0.1:{server.server_port}/v1",
                "--model", "local-test", "--params-b", "7", "--enforce-budget", "--checkpoint", str(journal),
                "--out", str(output), "--max-retries", "1", "--timeout", "5"]

        def jobs(cases, *_):
            return (judge_runner.Evidence(case["case_id"], "table_grid", pdf, (1,), [2, 2, 180, 200],
                                          [{"grid": [[case["case_id"]]]}]) for case in cases)

        stdout, stderr = StringIO(), StringIO()
        with (
            patch.object(cli.evaluation, "load_gold", return_value=gold),
            patch.object(cli.evaluation, "Release", return_value=release),
            patch.object(cli, "case_jobs", side_effect=jobs),
            redirect_stderr(stderr),
            redirect_stdout(stdout),
        ):
            self.assertEqual(cli.main(args), 2)
            self.assertFalse(output.exists())
            completed = json.loads(journal.read_text(encoding="utf-8").splitlines()[1])
            self.assertEqual(completed["case_id"], "first")
            with journal.open("ab") as stream:
                stream.write(b'{"case_id":"interrupted')
            self.assertEqual(cli.main(args), 0)
            self.assertEqual(cli.main([*args, "--params-b", "9"]), 2)
        self.assertIn("1 resumed", stdout.getvalue())
        self.assertEqual(len(requests), 5)
        for path, request in requests:
            self.assertEqual(path, "/v1/chat/completions")
            items = request["messages"][1]["content"]
            url = next(item["image_url"]["url"] for item in items if item["type"] == "image_url")
            self.assertTrue(b64decode(url.split(",", 1)[1]).startswith(b"\x89PNG\r\n\x1a\n"))
        ordered = [json.loads(request["messages"][1]["content"][0]["text"])["extraction"][0]["grid"][0][0]
                   for _, request in requests]
        self.assertEqual(ordered, ["first", "first", "second", "second", "second"])
        payload = json.loads(output.read_bytes())
        eval_gold.validate_schema(payload, eval_gold.SCHEMA_JUDGE, "test verdicts")
        self.assertEqual([item["case_id"] for item in payload["verdicts"]], ["first", "second"])
        self.assertEqual(payload["judge"]["prompt_sha256"], eval_gold.sha256_lf(cli.PROMPT))

    def test_cross_reader_uses_no_reference_values_and_catches_missing_numbers(self):
        tree = ast.parse(Path(judge_runner.__file__).read_bytes())
        self.assertFalse(any(isinstance(node, ast.Constant) and node.value in ("ground_truth", "ground_truth_ref")
                             for node in ast.walk(tree)))
        layer = {"height": 100, "width": 100, "upright_turn": 0,
                 "words": [{"text": v, "bbox": [x, 10, x + 2, 12], "row": 1}
                           for x, v in ((5, "10"), (15, "20"), (30, "30"))]}
        evidence = judge_runner.Evidence("fixture", "table_grid", self.workspace / "source.pdf", (1,), [0, 0, 50, 50], [])
        table = {"regions": [{"page": 1, "bbox": [0, 0, 50, 50]}], "grid": [["10", "20"]], "pages": [1]}
        with patch.object(judge_runner, "source_page", return_value=layer):
            self.assertEqual(judge_runner.cross_reader(evidence)["verdict"], "defective")
            evidence.records.append(table)
            self.assertEqual(judge_runner.cross_reader(evidence)["verdict"], "defective")
            table["grid"][0].append("30")
            self.assertEqual(judge_runner.cross_reader(evidence)["verdict"], "ok")

    def test_inflight_success_remains_checkpointable_after_another_case_fails(self):
        def backend(ident):
            if ident == "broken":
                raise RuntimeError("retry budget exhausted")
            return judge_runner.verdict(ident, "ok", "Source agrees.")

        stream = cli.execute(["broken", "completed"], backend, concurrency=2)
        self.assertEqual(next(stream)["case_id"], "completed")
        with self.assertRaisesRegex(RuntimeError, "retry budget exhausted"):
            next(stream)

    def test_prevalence_intervals_and_capacity(self):
        p = prevalence({"TP": 80, "FN": 20, "TN": 90, "FP": 10, "kappa": {"kappa": .7}}, 240, 1000)
        self.assertAlmostEqual(p["estimate"], .2)
        self.assertLess(p["bootstrap_95"]["low"], p["estimate"])
        self.assertGreater(p["bootstrap_95"]["high"], p["estimate"])
        self.assertEqual(prevalence({"TP": 50, "FN": 50, "TN": 50, "FP": 50, "kappa": {"kappa": 0}},
                                    240, 1000)["status"], "UNINFORMATIVE_JUDGE")
        settings = {"pipeline_s_per_page": 3.6, "cross_reader_s_per_page": .36, "provenance_s_per_page": .18, "vlm_s_per_page": 1.8,
                    "human_s_per_page": 18, "critical_share_of_routed": .1, "pipeline_ram_gib": 5,
                    "cross_reader_ram_gib": 1, "vlm_host_ram_gib": 8, "vlm_vram_gib": 16,
                    "cpu_hour_usd": .1, "gpu_hour_usd": 1, "human_hour_usd": 30}
        result = capacity(100000, 20, settings, .2)
        modes = result["modes"]
        self.assertEqual(result["pages"], 2000000)
        self.assertAlmostEqual(modes["hybrid"]["cpu_hours"], 2300)
        self.assertAlmostEqual(modes["hybrid"]["gpu_hours"], 200)
        self.assertAlmostEqual(modes["hybrid"]["human_effort_reduction_pct"], 98)
        self.assertAlmostEqual(modes["human_review"]["human_hours"], 10000)
