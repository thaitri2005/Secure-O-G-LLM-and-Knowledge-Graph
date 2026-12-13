"""Evaluate Track C's acceptance gates against the loaded stores (plan R6, D-72).

    python platform/gates.py data/interim/k1/demo-v3
    python platform/gates.py data/interim/k1/demo-v3 --gates configs/benchmarks/track_c_gates_v1.json --out-json <file>

Every metric is measured now, from the release folder, the stores and the `runs` table, except the scale gates,
which read the report platform/scale_test.py wrote. A gate's status is `MET`, `NOT MET` or `NOT MEASURED` (with the
reason); nothing is assumed. Exit code 1 when any blocking gate is not met or not measured. The thresholds and what
each gate means are in docs/tracks/C-storage/ACCEPTANCE_CRITERIA.md. Connection settings: BACKEND_DSN, NEO4J_URI,
NEO4J_USER, NEO4J_PASSWORD.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import psycopg  # noqa: E402

import k1_store  # noqa: E402
import load_k1  # noqa: E402
import load_security  # noqa: E402
import validate_k1  # noqa: E402
from load_events_neo4j import DSN, PASSWORD, URI, USER  # noqa: E402

GATES = ROOT / "configs/benchmarks/track_c_gates_v1.json"
MODEL = "qwen3-embedding-0.6b"
OPS = {"==": lambda a, b: a == b, "<=": lambda a, b: a <= b, ">=": lambda a, b: a >= b}


class NotMeasured(Exception):
    """A metric that cannot be measured here; the message says why."""


def runs_of(cur, release: str, digest: str) -> list[dict]:
    """Successful runs of this build of the release, newest first."""
    cur.execute("SELECT record FROM runs WHERE release = %s AND status = 'succeeded' "
                "AND record ->> 'sha256sums_sha256' = %s ORDER BY started_at DESC", (release, digest))
    return [r[0] for r in cur.fetchall()]


def measure(release_dir: Path, dsn: str, neo4j: tuple[str, str, str]) -> dict:
    """metric name -> value, or -> NotMeasured for the ones that could not be measured."""
    from neo4j import GraphDatabase
    release = release_dir.name
    digest = hashlib.sha256((release_dir / "SHA256SUMS").read_bytes()).hexdigest()
    m: dict = {"release.validator_problems": len(validate_k1.check_release(release_dir))}
    package = load_k1.read_package(release_dir)
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT sha256sums_sha256 FROM k1_releases WHERE release = %s", (release,))
        held = cur.fetchone()
        if held is None or held[0] != digest:
            raise SystemExit(f"the store does not hold this build of {release}: load it first")
        with contextlib.redirect_stdout(io.StringIO()):
            m["store.readback_problems"] = len(load_k1.check(cur, release, package))
        m["store.chunks_differing"] = len(k1_store.compare(k1_store.read_chunks(release, dsn), package["chunks"]))
        cur.execute("SELECT count(*) FROM chunks c JOIN files f USING (file_id) WHERE f.release = %s AND NOT EXISTS "
                    "(SELECT 1 FROM chunk_vectors v WHERE v.chunk_id = c.chunk_id AND v.embedding_model = %s)",
                    (release, MODEL))
        m["vectors.chunks_without_vector"] = cur.fetchone()[0]
        cur.execute("SELECT chunk_id FROM chunks c JOIN files f USING (file_id) WHERE f.release = %s", (release,))
        in_store = {r[0] for r in cur.fetchall()}
        runs = runs_of(cur, release, digest)
        embedded = [r for r in runs if "embed" not in r.get("skipped", [])]
        m["vectors.search_parity_runs_failed"] = 0 if embedded else NotMeasured(
            "no successful run of this build has run the embed step, which compares SQL and in-memory search")
        events = [r for r in runs if "load events" in r.get("counts", {})]
        m["graph.plans_not_replayed"] = (events[0]["counts"]["load events"]["plans"]
                                         - events[0]["counts"]["load events"]["plans_same"]) if events else NotMeasured(
            "no successful run of this build has loaded the event region")
        same = [r for r in runs if r.get("skipped") == runs[0].get("skipped") and r.get("facts") == runs[0].get("facts")
                and set(r.get("counts", {})) == set(runs[0].get("counts", {}))] if runs else []
        m["runs.rerun_counts_differ"] = (int(same[0]["counts"] != same[1]["counts"]) if len(same) >= 2 else
                                         NotMeasured("fewer than two successful runs of this build with the same options"))
        cur.execute("SELECT to_regclass('k1_security_sources') IS NOT NULL")
        if cur.fetchone()[0]:
            store_keys: set[tuple] = set()
            for sql in load_security.STORE_KEYS.values():
                cur.execute(sql, {"r": release})
                store_keys |= {tuple(r) for r in cur.fetchall()}
            cur.execute("SELECT record_type, file_id, record_id, page FROM k1_security WHERE release = %s", (release,))
            m["labels.records_without_label"] = len(store_keys - {tuple(r) for r in cur.fetchall()})
            cur.execute("SELECT record FROM k1_security WHERE release = %s", (release,))
            stored_rows = [r[0] for r in cur.fetchall()]
        else:
            m["labels.records_without_label"] = len(in_store)
            stored_rows = []
    sidecars = load_security.SIDECARS / release
    try:   # the verified sidecar when this machine has it; else the labels as the store holds them
        rows = load_security.verify(release_dir, sidecars)[1]
    except load_security.CheckFailed:
        rows = stored_rows
    with GraphDatabase.driver(neo4j[0], auth=neo4j[1:], notifications_min_severity="OFF") as driver:
        driver.verify_connectivity()
        cited = {label: {r["c"] for r in driver.execute_query(
            f"MATCH (:{label})-[:FROM]->(c:Chunk) WHERE NOT c.chunk_id CONTAINS '#' RETURN DISTINCT c.chunk_id AS c").records}
            for label in ("Event", "Fact")}
        m["graph.event_chunks_missing"] = len(cited["Event"] - in_store)
        m["graph.fact_chunks_missing"] = len(cited["Fact"] - in_store)
        m["labels.graph_nodes_without_roles"] = sum(r["n"] for r in driver.execute_query(
            "MATCH (n) WHERE (n:Chunk OR n:Fact OR n:Event OR n:CasingString) AND n.allowed_roles IS NULL "
            "RETURN count(n) AS n").records)
        if rows:
            leaks = load_security.leak_check(dsn, driver, release, rows)
            m["labels.records_beyond_labels"] = sum(r["leaks"] + r["missing"] for r in leaks.values())
        else:
            m["labels.records_beyond_labels"] = NotMeasured("no labels for this release")
    m["backup.restore_differences"] = NotMeasured("not checked: run with --restore-check")
    return m


RESTORE_TABLES = ("k1_releases", "files", "pages", "parents", "k1_tables", "forms", "chunks", "chunk_id_map",
                  "chunk_vectors", "k1_security_sources", "k1_security", "runs")


def restore_check(dsn: str) -> int:
    """Dump the database as platform/server/backup.sh does (pg_dump -Fc), restore it into a scratch database
    `kg_restore_check` in the same container, and count the rows of every table that holds a release in both.
    Returns the number of tables whose counts differ; the scratch database is dropped afterwards."""
    compose = ["docker", "compose", "-f", str(HERE / "docker-compose.yml"), "exec", "-T", "postgres"]
    scratch = "kg_restore_check"

    def sh(command: str) -> None:
        done = subprocess.run(compose + ["sh", "-c", command], capture_output=True, text=True, timeout=1800)
        if done.returncode != 0:
            raise NotMeasured(f"restore failed: {done.stderr.strip()[:200]}")

    try:
        sh(f"dropdb -U kg --if-exists {scratch} && createdb -U kg {scratch} && "
           f"pg_dump -U kg -d kg -Fc | pg_restore -U kg -d {scratch} --no-owner --exit-on-error")
    except (OSError, subprocess.SubprocessError) as error:
        raise NotMeasured(f"docker compose cannot be run here: {error}") from None
    try:
        counts = []
        for target in (dsn, dsn.rsplit("/", 1)[0] + "/" + scratch):
            with psycopg.connect(target) as conn, conn.cursor() as cur:
                found = {}
                for t in RESTORE_TABLES:
                    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (t,))
                    if cur.fetchone()[0]:
                        cur.execute(f"SELECT count(*) FROM {t}")
                        found[t] = cur.fetchone()[0]
                counts.append(found)
        return sum(1 for t in set(counts[0]) | set(counts[1]) if counts[0].get(t) != counts[1].get(t))
    finally:
        sh(f"dropdb -U kg --if-exists {scratch}")


def scale_metric(gate: dict) -> float:
    path = ROOT / gate["report"]
    if not path.is_file():
        raise NotMeasured(f"no scale report at {gate['report']}")
    report = json.loads(path.read_text(encoding="utf-8"))
    big = [s for s in report["scales"] if s["scale"] >= gate.get("min_scale", 1)]
    if not big:
        raise NotMeasured(f"the report reaches {max(s['scale'] for s in report['scales'])} times, not {gate['min_scale']}")
    value = max(big, key=lambda s: s["scale"])
    for part in gate["metric"].split(".")[1:]:
        value = value[part]
    return value


def evaluate(spec: dict, metrics: dict) -> list[dict]:
    results = []
    for gate in spec["gates"]:
        try:
            value = scale_metric(gate) if gate["metric"].startswith("scale.") else metrics[gate["metric"]]
            if isinstance(value, NotMeasured):
                raise value
            status = "MET" if OPS[gate["op"]](value, gate["threshold"]) else "NOT MET"
            results.append({**gate, "measured": value, "status": status})
        except NotMeasured as reason:
            results.append({**gate, "measured": None, "status": "NOT MEASURED", "reason": str(reason)})
    return results


def table(results: list[dict]) -> str:
    lines = ["| Gate | Metric | Threshold | Kind | Measured | Status |", "|---|---|---|---|---|---|"]
    for r in results:
        measured = r["measured"] if r["measured"] is not None else "-"
        status = r["status"] + (f" ({r['reason']})" if r.get("reason") else "")
        lines.append(f"| `{r['id']}` | `{r['metric']}` | {r['op']} {r['threshold']} | {r['kind']} | {measured} | {status} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("release", type=Path, help="the release folder the stores hold")
    parser.add_argument("--gates", type=Path, default=GATES)
    parser.add_argument("--out-json", type=Path)
    parser.add_argument("--restore-check", action="store_true",
                        help="gate c15: dump and restore PostgreSQL into a scratch database (needs docker compose)")
    args = parser.parse_args(argv)
    spec = json.loads(args.gates.read_text(encoding="utf-8"))
    metrics = measure(args.release.resolve(), DSN, (URI, USER, PASSWORD))
    if args.restore_check:
        try:
            metrics["backup.restore_differences"] = restore_check(DSN)
        except NotMeasured as reason:
            metrics["backup.restore_differences"] = reason
    results = evaluate(spec, metrics)
    print(table(results))
    failed = [r["id"] for r in results if r["kind"] == "blocking" and r["status"] != "MET"]
    print(f"\n{sum(r['status'] == 'MET' for r in results)} of {len(results)} gates met; "
          + (f"blocking gates not met: {', '.join(failed)}" if failed else "every blocking gate met"))
    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps({"schema_version": spec["schema_version"], "release": args.release.name,
                                             "gates": results}, indent=1) + "\n", encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
