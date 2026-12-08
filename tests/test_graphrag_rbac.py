"""RBAC fail-closed verification and adversarial zero-leakage tests (D-71)."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from graphrag import coordinator
from graphrag.data import Chunk
from graphrag.events import Event
from graphrag.lanes import Engine
from graphrag.rbac import AccessPolicy


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class _EchoClient:
    def __init__(self, reply_fn):
        self.reply_fn = reply_fn

    def chat(self, messages, schema=None, max_tokens=200):
        parsed = self.reply_fn(messages)
        return SimpleNamespace(parsed=parsed, text=json.dumps(parsed), prompt_tokens=50, completion_tokens=20,
                               seconds=0.01, cached=False, cost_usd=0.0, provider="stub")


class RBACTests(unittest.TestCase):
    def _build_policy(self) -> AccessPolicy:
        rows = [
            {"record_type": "chunk", "chunk_id": "f_ops:s1:c0", "allowed_roles": ["drilling_engineer", "operations_manager", "executive"]},
            {"record_type": "chunk", "chunk_id": "f_fin:s1:c0", "allowed_roles": ["finance_controller", "operations_manager", "executive"]},
            {"record_type": "page", "file_id": "f_ops", "page": 1, "allowed_roles": ["drilling_engineer", "operations_manager", "executive"]},
            {"record_type": "page", "file_id": "f_fin", "page": 1, "allowed_roles": ["finance_controller", "operations_manager", "executive"]},
        ]
        return AccessPolicy.from_rows(rows, verified=True)

    def test_fail_closed_sidecar_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rel, sc = root / "rel", root / "sc"
            rel.mkdir()
            sc.mkdir()
            sums = rel / "SHA256SUMS"
            sums.write_text("abc  chunks.jsonl\n", encoding="utf-8")
            (rel / "manifest.json").write_text(json.dumps({"identity": "id-1"}), encoding="utf-8")
            sec = sc / "security_metadata.jsonl"
            row = {"record_type": "chunk", "chunk_id": "c1", "allowed_roles": ["drilling_engineer"]}
            sec.write_text(json.dumps(row) + "\n", encoding="utf-8")
            manifest = {
                "release": {"sha256sums_sha256": _sha256(sums), "manifest_identity": "id-1"},
                "files": {"security_metadata.jsonl": {"sha256": _sha256(sec), "rows": 1}},
            }
            (sc / "sidecars-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            ok = AccessPolicy.from_sidecars(rel, sc)
            self.assertTrue(ok.verified)
            self.assertTrue(ok.can_read_chunk("c1", "drilling_engineer"))

            # Tamper with security_metadata.jsonl -> fail closed (deny all)
            sec.write_text(json.dumps({"record_type": "chunk", "chunk_id": "c1", "allowed_roles": ["anyone"]}) + "\n",
                           encoding="utf-8")
            tampered = AccessPolicy.from_sidecars(rel, sc)
            self.assertFalse(tampered.verified)
            self.assertFalse(tampered.can_read_chunk("c1", "drilling_engineer"))
            self.assertFalse(tampered.can_read_chunk("c1", "anyone"))

    def test_zero_leakage_across_roles_in_coordinator(self):
        policy = self._build_policy()
        ops_chunk = Chunk("f_ops:s1:c0", "AK-3_EOWR", 1, "text", "AK-3 reached total depth 1955 ft.", "Summary")
        fin_chunk = Chunk("f_fin:s1:c0", "AK-3_AFE", 1, "text", "AK-3 AFE Amount: $4,250,000.", "Cost")
        facts = [
            {"well": "AK-3", "property": "total_depth", "value": "1955", "unit": "ft", "qualifier": "actual", "context": {}, "chunk": "f_ops:s1:c0", "chunks": ["f_ops:s1:c0"]},
            {"well": "AK-3", "property": "afe_cost", "value": "4250000", "unit": "USD", "qualifier": "actual", "context": {}, "chunk": "f_fin:s1:c0", "chunks": ["f_fin:s1:c0"]},
        ]
        events = [
            Event("2016-08-20", "00:00", "06:00", 6.0, 1955.0, "DRILL", None, "Drilling", ("f_ops:s1:c0",)),
        ]
        engine = Engine([ops_chunk, fin_chunk], [], events, facts, access=policy)

        def frame_reply(_msgs):
            return {
                "kind": "lookup", "report_type": "end_of_well",
                "operation": "not_answerable", "well": "AK-3", "code": "", "non_productive": False,
                "npt_code": "", "date_from": "", "date_to": "", "group_by": "", "min_hours_per_day": 0, "depth_ft": 0,
                "problem": {"date": "", "depth_ft": 0, "npt_code": "", "keywords": []},
            }

        seen_prompts: list[str] = []

        def answer_reply(msgs):
            user_msg = msgs[-1]["content"]
            seen_prompts.append(user_msg)
            if "4,250,000" in user_msg or "4250000" in user_msg:
                return {"evidence": "f_fin:s1:c0", "status": "answered",
                        "answers": [{"value": "4250000", "unit": "USD", "chunk": "f_fin:s1:c0", "quote": "$4,250,000"}]}
            return {"evidence": "", "status": "not_stated", "answers": []}

        fc, ac = _EchoClient(frame_reply), _EchoClient(answer_reply)

        # drilling_engineer must NEVER see f_fin:s1:c0 or 4250000 in prompt, passages, facts, or answer
        seen_prompts.clear()
        res_eng = coordinator.answer({"id": "sec1", "kind": "lookup", "question": "What is the AK-3 AFE Amount?", "gold": []}, engine, fc, ac,
                                     role="drilling_engineer")
        self.assertEqual(res_eng["status"], "not_stated")
        self.assertNotIn("f_fin:s1:c0", res_eng["shown_passages"])
        self.assertFalse(any("4,250,000" in p or "4250000" in p for p in seen_prompts))

        # finance_controller CAN see f_fin:s1:c0
        seen_prompts.clear()
        res_fin = coordinator.answer({"id": "sec2", "kind": "lookup", "question": "What is the AK-3 AFE Amount?", "gold": []}, engine, fc, ac,
                                     role="finance_controller")
        self.assertEqual(res_fin["status"], "answered")
        self.assertIn("4250000", res_fin["values"])

        # unknown role sees nothing
        res_anon = coordinator.answer({"id": "sec3", "kind": "lookup", "question": "What is the AK-3 AFE Amount?", "gold": []}, engine, fc, ac,
                                      role="unknown_role")
        self.assertEqual(res_anon["status"], "not_stated")
        self.assertEqual(res_anon["shown_passages"], [])

    def test_fastapi_http_rbac_zero_leakage(self):
        from fastapi.testclient import TestClient
        from backend.app import create_app
        from backend.questions import JsonlQuestionLog
        from backend.service import Service

        policy = self._build_policy()
        ops_chunk = Chunk("f_ops:s1:c0", "f_ops", 1, "text", "AK-3 reached total depth 1955 ft.", "Summary")
        fin_chunk = Chunk("f_fin:s1:c0", "f_fin", 1, "text", "AK-3 AFE Amount: $4,250,000.", "Cost")
        facts = [
            {"well": "AK-3", "property": "total_depth", "value": "1955", "unit": "ft", "qualifier": "actual", "context": {}, "chunk": "f_ops:s1:c0", "chunks": ["f_ops:s1:c0"]},
            {"well": "AK-3", "property": "afe_cost", "value": "4250000", "unit": "USD", "qualifier": "actual", "context": {}, "chunk": "f_fin:s1:c0", "chunks": ["f_fin:s1:c0"]},
        ]
        engine = Engine([ops_chunk, fin_chunk], [], [], facts, access=policy)

        def frame_reply(_msgs):
            return {
                "kind": "lookup", "report_type": "end_of_well",
                "operation": "not_answerable", "well": "AK-3", "code": "", "non_productive": False,
                "npt_code": "", "date_from": "", "date_to": "", "group_by": "", "min_hours_per_day": 0, "depth_ft": 0,
                "problem": {"date": "", "depth_ft": 0, "npt_code": "", "keywords": []},
            }

        def answer_reply(msgs):
            user_msg = msgs[-1]["content"]
            if "4,250,000" in user_msg or "4250000" in user_msg:
                return {"evidence": "f_fin:s1:c0", "status": "answered",
                        "answers": [{"value": "4250000", "unit": "USD", "chunk": "f_fin:s1:c0", "quote": "$4,250,000"}]}
            return {"evidence": "", "status": "not_stated", "answers": []}

        with tempfile.TemporaryDirectory() as tmp:
            qlog = JsonlQuestionLog(Path(tmp) / "questions.jsonl")
            svc = Service(engine, _EchoClient(frame_reply), _EchoClient(answer_reply), qlog,
                          {"frame": {"endpoint": "stub", "model": "stub"}, "answer": {"endpoint": "stub", "model": "stub"}})
            client = TestClient(create_app(svc))

            # Questions endpoint enforces role pre-ranking
            r_eng = client.post("/v1/questions", json={"question": "What is the AK-3 AFE Amount?"},
                                headers={"X-User-Role": "drilling_engineer"})
            self.assertEqual(r_eng.status_code, 200)
            self.assertEqual(r_eng.json()["status"], "not_stated")

            r_fin = client.post("/v1/questions", json={"question": "What is the AK-3 AFE Amount?"},
                                headers={"X-User-Role": "finance_controller"})
            self.assertEqual(r_fin.status_code, 200)
            self.assertEqual(r_fin.json()["status"], "answered")

            # Chunk and page routes deny unauthorized roles with 404
            self.assertEqual(client.get("/v1/chunks/f_fin:s1:c0", headers={"X-User-Role": "drilling_engineer"}).status_code, 404)
            self.assertEqual(client.get("/v1/chunks/f_fin:s1:c0", headers={"X-User-Role": "finance_controller"}).status_code, 200)
            self.assertEqual(client.get("/v1/files/f_fin/pages/1", headers={"X-User-Role": "drilling_engineer"}).status_code, 404)
            self.assertEqual(client.get("/v1/files/f_fin/pages/1", headers={"X-User-Role": "finance_controller"}).status_code, 200)

            # Admin routes return 403 for non-admin roles and 200 for executive
            self.assertEqual(client.get("/v1/admin/questions", headers={"X-User-Role": "drilling_engineer"}).status_code, 403)
            self.assertEqual(client.get("/v1/admin/questions", headers={"X-User-Role": "executive"}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
