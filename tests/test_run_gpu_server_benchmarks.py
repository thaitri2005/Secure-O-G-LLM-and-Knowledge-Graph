"""Exercise the server benchmark with local multimodal requests and durable resumption."""
from __future__ import annotations

from base64 import b64decode
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from pypdf import PdfWriter

from graph_builder.corpus import eval_gold
from scripts import run_gpu_server_benchmarks as tool
from tests.test_evaluate_track_a_ingestion import case, chunk, table, write_release


class GPUBenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.out = self.base / "out"
        self.gold = self.base / "gold.json"
        self.timings = self.base / "timings.json"
        self.timings.write_text(json.dumps({
            "pipeline_s_per_page": 1, "pipeline_ram_gib": 2, "cross_reader_ram_gib": 1,
            "vlm_host_ram_gib": 4, "vlm_vram_gib": 8, "human_s_per_page": 30,
            "vlm_s_per_page": 2, "critical_share_of_routed": 0.2, "cpu_hour_usd": 0.1,
            "gpu_hour_usd": 1, "human_hour_usd": 35,
        }), encoding="utf-8")
        cases, sources, self.releases = [], {}, []
        for index, marker in enumerate(("verified sample", "changed sample")):
            file_id = f"f{index}"
            pdf = self.base / f"{file_id}.pdf"
            writer = PdfWriter()
            writer.add_blank_page(width=200 + index, height=240)
            writer.write(pdf)
            digest = eval_gold.sha256_file(pdf)
            sources[file_id] = {"original_name": pdf.name, "sha256": digest, "in_demo_release": index == 0,
                                "local_pdf": pdf.name, "purposes": ["gold"]}
            grid = [["Label", "Value"], [marker, "20" if index else "10"]]
            part = {"page": 1, "bbox": [0, 0, 100, 50], "row_start": 0, "row_end": 2,
                    "source_ref": "#/tables/0"}
            record = table(file_id, 1, [1], [part], grid)
            release = write_release(self.base / f"rel{index}", file_id, digest, 1, [record], [],
                                    [chunk(file_id, "s1:c0", 1, "Source grid text")])
            self.releases.append(str(release))
            truth = {"header_rows": 1, "num_rows": 2, "num_cols": 2, "grid": [["Label", "Value"], [marker, "10"]]}
            cases.append(case(f"case-{index}", file_id, [1], "table_grid", truth, bbox=[0, 0, 100, 50]))
        self.gold.write_text(json.dumps({
            "schema_version": "track_a_gold/1", "name": "local_stub", "frozen": "2026-11-30",
            "verification_policy": "fixture", "frames": {"bbox": "fixture"}, "sources": sources,
            "strata": {key: {"description": key, "status": "EVALUATED"} for key in eval_gold.STRATA}, "cases": cases,
        }), encoding="utf-8")

    def args(self, url):
        return ["--base-url", url, "--api-key-env", "TRACK_A_TEST_TOKEN", "--model", "local-model",
                "--params-b", "7", "--raw", str(self.base), "--gold", str(self.gold),
                "--timings", str(self.timings), "--out-dir", str(self.out), "--max-retries", "0",
                "--concurrency", "1", "--releases", *self.releases]

    def test_local_api_checkpoint_resume_calibration_and_projection(self):
        requests = []
        replies = [(200, "ok"), (503, None), (200, "defective")]
        token = "local-fixture-token"

        class Handler(BaseHTTPRequestHandler):
            def reply(self, code, data=None):
                self.send_response(code)
                self.end_headers()
                if data:
                    self.wfile.write(json.dumps(data).encode())

            def do_GET(self):
                requests.append((self.path, self.headers.get("Authorization"), None))
                self.reply(200, {"data": [{"id": "local-model"}]})

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, self.headers.get("Authorization"), payload))
                code, verdict = replies.pop(0)
                result = {"verdict": verdict, "rationale": "Mock assessment of visible evidence"}
                self.reply(code, {"choices": [{"message": {"content": json.dumps(result)}}]} if verdict else None)

            def log_message(self, *_):
                pass

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        args = self.args(f"http://127.0.0.1:{server.server_port}")
        stdout, stderr = StringIO(), StringIO()
        with (
            patch.dict(tool.os.environ, {"TRACK_A_TEST_TOKEN": token}),
            patch.object(eval_gold.Release, "validator", return_value={"status": "pass", "counts": {}, "errors": [],
                                                                       "error_count": 0}),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            self.assertEqual(tool.main(args), 2)
            self.assertEqual(json.loads((self.out / "manifest.json").read_bytes())["status"], "incomplete")
            self.assertEqual(tool.checkpoint_count(self.out / "checkpoint_1.jsonl"), 1)
            self.assertEqual(tool.main([*args, "--resume"]), 0, stderr.getvalue())
        self.assertEqual([req[0] for req in requests],
                         ["/v1/models", "/v1/chat/completions", "/v1/chat/completions", "/v1/models", "/v1/chat/completions"])
        self.assertTrue(all(req[1] == f"Bearer {token}" for req in requests))
        for _, _, req in requests:
            if req is not None:
                image = next(item["image_url"]["url"] for item in req["messages"][1]["content"] if item["type"] == "image_url")
                self.assertTrue(b64decode(image.split(",", 1)[1]).startswith(b"\x89PNG"))
        self.assertNotIn(token, stdout.getvalue() + stderr.getvalue())
        manifest = json.loads((self.out / "manifest.json").read_bytes())
        self.assertNotIn(token, json.dumps(manifest))
        self.assertEqual(manifest["status"], "complete")
        self.assertEqual(manifest["steps"]["vlm_1"]["resumed_cases"], 1)
        data = json.loads((self.out / "judge_vlm.jsonl").read_bytes())
        eval_gold.validate_schema(data, eval_gold.SCHEMA_JUDGE, "test")
        self.assertEqual([row["case_id"] for row in data["verdicts"]], ["case-0", "case-1"])
        metrics = json.loads((self.out / "calibration.json").read_bytes())["judges"]["openai_vlm"]["silver_reference"]
        self.assertEqual(metrics["sensitivity"], 1)
        self.assertEqual(metrics["specificity"], 1)
        self.assertEqual(metrics["abstention_rate"], 0)
        projection = json.loads((self.out / "scale_projection_100k_vlm.json").read_bytes())
        self.assertEqual(projection["capacity"]["pages"], 2_000_000)
        self.assertIn("cross_reader_only", projection["capacity"]["modes"])

    def test_dry_run_and_model_budget_do_not_contact_server(self):
        with patch.object(tool, "preflight") as check, redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            args = self.args("http://127.0.0.1:1")
            self.assertEqual(tool.main([*args, "--dry-run"]), 0)
            self.assertEqual(tool.main([*args, "--dry-run", "--params-b", "9"]), 2)
            self.assertEqual(tool.main([*args, "--dry-run", "--params-b", "9", "--allow-larger-model"]), 0)
        check.assert_not_called()
        self.assertFalse(self.out.exists())
