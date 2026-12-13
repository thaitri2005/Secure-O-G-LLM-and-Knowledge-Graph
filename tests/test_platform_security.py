"""The access-label loader (platform/load_security.py, plan R1): how a node's roles follow from its chunks, without
services; the fail-closed sidecar checks on a copy of a real label folder; and the leak check against the real
stores. Tests needing the release, its labels or the stores skip when they are not on this machine."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "platform"))

import load_security  # noqa: E402

RELEASE = Path(os.environ.get("PLATFORM_K1_RELEASE") or ROOT / "data/interim/k1/demo-v3")
SIDECARS = load_security.SIDECARS / RELEASE.name
OPS = frozenset({"drilling_engineer", "well_site_geologist", "operations_manager", "executive"})
FIN = frozenset({"operations_manager", "finance_controller", "executive"})


class CombineTests(unittest.TestCase):
    def test_a_node_gets_the_roles_that_may_read_all_its_chunks_and_the_highest_tier(self):
        rank = load_security.tiers()
        self.assertEqual(load_security.combine([(OPS, "technical_standard"), (FIN, "confidential_financial")], rank),
                         (["executive", "operations_manager"], "confidential_financial"))
        self.assertEqual(load_security.combine([(OPS, "technical_standard"), (OPS, "operational_internal")], rank),
                         (sorted(OPS), "operational_internal"))

    def test_an_unlabelled_chunk_or_no_chunk_hides_the_node_from_everyone(self):
        rank = load_security.tiers()
        self.assertEqual(load_security.combine([(OPS, "technical_standard"), None], rank), ([], None))
        self.assertEqual(load_security.combine([], rank), ([], None))

    def test_facts_events_and_casing_strings(self):
        chunks = {"a": (OPS, "technical_standard"), "b": (FIN, "confidential_financial")}
        ctx = json.dumps({"casing_size_in": "9-5/8"})
        sources = [
            {"label": "Chunk", "key": "a", "chunks": ["a"], "well": None, "property": None, "context": None},
            {"label": "Chunk", "key": "z", "chunks": ["z"], "well": None, "property": None, "context": None},
            {"label": "Fact", "key": "f1", "chunks": ["a"], "well": "W", "property": "casing_depth", "context": ctx},
            {"label": "Fact", "key": "f2", "chunks": ["b"], "well": "W", "property": "casing_weight", "context": ctx},
            {"label": "Fact", "key": "f3", "chunks": ["z"], "well": "W", "property": "hole_size", "context": "{}"},
            {"label": "Event", "key": "e1", "chunks": ["a", "b"], "well": None, "property": None, "context": None},
            {"label": "CasingString", "key": "W|9-5/8", "chunks": [], "well": "W", "property": "9-5/8", "context": None},
            {"label": "CasingString", "key": "W|7", "chunks": [], "well": "W", "property": "7", "context": None},
        ]
        out = load_security.graph_labels(sources, chunks)
        self.assertEqual(out[("Chunk", "a")]["allowed_roles"], sorted(OPS))
        self.assertEqual(out[("Chunk", "z")], {"allowed_roles": [], "sensitivity": None})   # no label: hidden
        self.assertEqual(out[("Fact", "f2")]["allowed_roles"], sorted(FIN))
        self.assertEqual(out[("Fact", "f3")]["allowed_roles"], [])
        self.assertEqual(out[("Event", "e1")], {"allowed_roles": ["executive", "operations_manager"],
                                                "sensitivity": "confidential_financial"})
        self.assertEqual(out[("CasingString", "W|9-5/8")]["allowed_roles"], ["executive", "operations_manager"])
        self.assertEqual(out[("CasingString", "W|7")]["allowed_roles"], [])   # no fact names it


@unittest.skipUnless((SIDECARS / "sidecars-manifest.json").is_file() and (RELEASE / "manifest.json").is_file(),
                     "no release with Track A's sidecars on this machine (data/interim/qa/<release>)")
class VerifyTests(unittest.TestCase):
    def copy(self) -> tuple[Path, Path]:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        release, sidecars = folder / RELEASE.name, folder / "qa"
        release.mkdir()
        for name in ("SHA256SUMS", "manifest.json"):
            shutil.copy(RELEASE / name, release / name)
        shutil.copytree(SIDECARS, sidecars)
        return release, sidecars

    def test_the_real_labels_verify(self):
        manifest, rows, _ = load_security.verify(RELEASE, SIDECARS)
        self.assertEqual(len(rows), manifest["files"]["security_metadata.jsonl"]["rows"])

    def test_a_widened_role_is_refused(self):
        release, sidecars = self.copy()
        path = sidecars / "security_metadata.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines()
        i = next(n for n, line in enumerate(lines) if '"confidential_financial"' in line and '"chunk"' in line)
        row = json.loads(lines[i])
        row["allowed_roles"] = sorted(set(row["allowed_roles"]) | {"drilling_engineer"})
        lines[i] = json.dumps(row)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with self.assertRaisesRegex(load_security.CheckFailed, "SHA-256"):
            load_security.verify(release, sidecars)

    def test_labels_of_another_build_are_refused(self):
        release, sidecars = self.copy()
        (release / "SHA256SUMS").write_text("0" * 64 + "  chunks.jsonl\n", encoding="utf-8")
        with self.assertRaisesRegex(load_security.CheckFailed, "another build"):
            load_security.verify(release, sidecars)

    def test_no_folder_is_refused(self):
        release, sidecars = self.copy()
        (sidecars / "sidecars-manifest.json").unlink()
        with self.assertRaisesRegex(load_security.CheckFailed, "no "):
            load_security.verify(release, sidecars)


def stores():
    """(dsn, driver) when both stores answer and hold the release's labels, else None."""
    try:
        import psycopg
        from neo4j import GraphDatabase
        with psycopg.connect(load_security.DSN, connect_timeout=3) as conn, conn.cursor() as cur:
            cur.execute("SELECT to_regclass('k1_security_sources') IS NOT NULL")
            if not cur.fetchone()[0]:
                return None
            cur.execute("SELECT 1 FROM k1_security_sources WHERE release = %s", (RELEASE.name,))
            if cur.fetchone() is None:
                return None
        driver = GraphDatabase.driver(load_security.URI, auth=(load_security.USER, load_security.PASSWORD),
                                      notifications_min_severity="OFF")
        driver.verify_connectivity()
        return load_security.DSN, driver
    except Exception:   # noqa: BLE001 - any store that does not answer skips the test
        return None


@unittest.skipUnless((SIDECARS / "sidecars-manifest.json").is_file(), "no sidecars on this machine")
class StoreTests(unittest.TestCase):
    def setUp(self):
        found = stores()
        if found is None:
            self.skipTest("the stores do not answer, or hold no labels for the release")
        self.dsn, self.driver = found
        self.addCleanup(self.driver.close)
        _, self.rows, _ = load_security.verify(RELEASE, SIDECARS)

    def test_no_role_sees_more_than_its_labels(self):
        result = load_security.leak_check(self.dsn, self.driver, RELEASE.name, self.rows)
        self.assertEqual(sorted(result), load_security.all_roles())
        for role, r in result.items():
            self.assertEqual((r["leaks"], r["missing"]), (0, 0), role)
        confidential = sum(1 for r in self.rows if r["record_type"] == "chunk"
                           and "drilling_engineer" not in r["allowed_roles"])
        self.assertGreater(confidential, 0)
        self.assertEqual(result["drilling_engineer"]["chunks"] + confidential, result["executive"]["chunks"])

    def test_the_check_finds_a_record_the_store_shows_beyond_the_labels(self):
        """Labels narrower than the store's: the store now shows a chunk the policy hides, which is a leak."""
        rows = [dict(r) for r in self.rows]
        i = next(n for n, r in enumerate(rows) if r["record_type"] == "chunk" and "drilling_engineer" in r["allowed_roles"])
        rows[i]["allowed_roles"] = ["executive"]
        result = load_security.leak_check(self.dsn, None, RELEASE.name, rows)
        self.assertEqual(result["drilling_engineer"]["leaks"], 1)


if __name__ == "__main__":
    unittest.main()
