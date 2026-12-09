"""Run the cross-track store checks using Track C's existing PostgreSQL and Neo4j loaders."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from time import perf_counter
from uuid import uuid4

import psycopg
from psycopg import sql
from neo4j import GraphDatabase

from graph_builder.corpus.k1_validate import rebuild_pages
from graphrag.retrieval import tokens
from scripts.run_cross_track_benchmarks import (
    BASELINE, CANDIDATE, FINANCE, K, ROOT, bm25_search, guard_financial_values, latency, rate, score_rbac,
)

DSN = "postgresql://kg:platform-dev@127.0.0.1:5434/kg"
NEO4J = "bolt://127.0.0.1:7687"
NEO4J_AUTH = ("neo4j", "platform-dev")
RBAC_SQL = """
WITH permitted AS (
    SELECT chunk_id FROM benchmark_security
    WHERE %s = ANY(allowed_roles) AND (%s::text[] IS NULL OR chunk_id = ANY(%s))
), query AS (SELECT to_tsquery('simple', %s) AS terms)
SELECT c.chunk_id FROM chunks c JOIN permitted p USING (chunk_id) CROSS JOIN query
ORDER BY ts_rank(c.benchmark_document, query.terms) DESC, c.seq, c.chunk_id
LIMIT %s
"""
UNFILTERED_SQL = """
WITH query AS (SELECT to_tsquery('simple', %s) AS terms)
SELECT c.chunk_id FROM chunks c CROSS JOIN query
ORDER BY ts_rank(c.benchmark_document, query.terms) DESC, c.seq, c.chunk_id
LIMIT %s
"""


def platform_module(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "platform" / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sql_rbac(loader, package: dict, local: dict, pool, queries, rules, repeats) -> tuple[dict, dict]:
    """Use session-local copies of Track C's tables for the paired demo-plus-local pools."""
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        for name in ("k1_releases", *loader.TABLE.values(), "chunk_id_map"):
            table = sql.Identifier(name)
            cur.execute(sql.SQL("CREATE TEMP TABLE {} (LIKE public.{} INCLUDING ALL)").format(table, table))
        loader.load(cur, "demo", package)
        loader.load(cur, "local", local)
        cur.execute("ALTER TABLE chunks ADD COLUMN benchmark_document tsvector")
        cur.execute("UPDATE chunks SET benchmark_document = to_tsvector('simple', concat_ws(' ', record->>'section', text))")
        cur.execute("CREATE TEMP TABLE benchmark_security (chunk_id text PRIMARY KEY, allowed_roles text[] NOT NULL)")
        cur.executemany("INSERT INTO benchmark_security VALUES (%s, %s)",
                        [(cid, sorted(rules[tier])) for cid, tier in pool.tiers.items()])
        cur.execute("SELECT count(*) FROM chunks c FULL JOIN benchmark_security s USING (chunk_id) "
                    "WHERE c.chunk_id IS NULL OR s.chunk_id IS NULL")
        if cur.fetchone()[0]:
            raise ValueError("PostgreSQL chunks and security metadata do not cover the same IDs")

        def search(question, role, allowed, scope=None):
            terms = " | ".join(dict.fromkeys(tokens(question)))
            if role is None:
                cur.execute(UNFILTERED_SQL, (terms, K))
            else:
                ids = sorted(scope) if scope is not None else None
                cur.execute(RBAC_SQL, (role, ids, ids, terms, K))
            return [row[0] for row in cur.fetchall()]

        raw = score_rbac(pool, queries, rules, search, repeats)
        cur.execute("UPDATE benchmark_security SET allowed_roles = %s WHERE chunk_id = ANY(%s)",
                    (sorted(rules[FINANCE]), sorted(pool.financial)))
        guarded = score_rbac(guard_financial_values(pool), queries, rules, search, repeats)
        return raw, guarded


def run_release(path: Path, replaces: str, out: Path) -> dict:
    env = {**os.environ, "BACKEND_DSN": DSN, "NEO4J_URI": NEO4J,
           "NEO4J_USER": NEO4J_AUTH[0], "NEO4J_PASSWORD": NEO4J_AUTH[1]}
    with TemporaryDirectory(prefix=f"{path.name}-", dir=out) as folder:
        completed = subprocess.run([sys.executable, str(ROOT / "platform/run_release.py"), str(path),
                                    "--skip-vectors", "--reload", "--replaces", replaces, "--out", folder],
                                   cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=180)
        log = out / f"load-{path.name}.log"
        log.write_text(completed.stdout + completed.stderr, encoding="utf-8", newline="\n")
        if completed.returncode:
            raise RuntimeError(f"Track C loader exited {completed.returncode}; see {log.relative_to(ROOT)}")
    with psycopg.connect(DSN) as conn:
        record = conn.execute("SELECT record FROM runs WHERE release = %s ORDER BY started_at DESC LIMIT 1",
                              (path.name,)).fetchone()[0]
    if record["status"] != "succeeded":
        raise RuntimeError(f"failed Track C run record for {path.name}")
    return {"counts": record["counts"], "seconds": record["seconds"], "status": record["status"],
            "sha256sums_sha256": record["sha256sums_sha256"], "facts_mode": record["facts"]}


def store_parity(name: str, package: dict, checker) -> dict:
    stored = checker.read_chunks(name, DSN)
    problems = checker.compare(stored, package["chunks"])
    with psycopg.connect(DSN) as conn:
        pages = [row[0] for row in conn.execute(
            "SELECT p.record FROM pages p JOIN files f USING (file_id) WHERE f.release = %s", (name,))]
    page_problems = []
    rebuilt, total = rebuild_pages({"pages": pages, "chunks": stored}, page_problems)
    return {"chunks_equal": rate(sum(a == b for a, b in zip(stored, package["chunks"])), len(package["chunks"])),
            "pages_rebuilt": rate(rebuilt, len(package["pages"])), "stored_pages": total,
            "chunk_problems": len(problems), "page_problems": len(page_problems)}


def release_signature(package: dict) -> tuple[int, str]:
    payload = "\n".join(f"{r['chunk_id']}|{r['sha256']}" for r in package["chunks"])
    return len(package["chunks"]), hashlib.md5(payload.encode(), usedforsecurity=False).hexdigest()


def switch_release(loader, packages, pointer, current, destination) -> None:
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM k1_releases WHERE release = %s", (current,))
        loader.load(cur, destination, packages[destination])
        cur.execute(sql.SQL("UPDATE {} SET release = %s").format(pointer), (destination,))


def verified_read(conn, pointer, search, signatures, records, question) -> tuple[str, bool]:
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        release = conn.execute(sql.SQL("SELECT release FROM {}").format(pointer)).fetchone()[0]
        ranked = search[release](question, None, None)
        signature = conn.execute("""
            SELECT count(*), md5(string_agg(c.chunk_id || '|' || c.sha256, chr(10) ORDER BY c.seq))
            FROM chunks c JOIN files f USING (file_id) WHERE f.release = %s
        """, (release,)).fetchone()
        hits = conn.execute("SELECT c.chunk_id, c.record FROM chunks c JOIN files f USING (file_id) "
                            "WHERE f.release = %s AND chunk_id = ANY(%s)", (release, ranked)).fetchall()
        return release, (signature == signatures[release] and len(hits) == len(ranked)
                         and all(record == records[release][cid] for cid, record in hits))


def concurrent_publish(loader, packages, demo, questions, readers) -> dict:
    schema_name = f"track_a_bench_{uuid4().hex}"
    schema = sql.Identifier(schema_name)
    pointer = sql.Identifier(schema_name, "current_release")
    with psycopg.connect(DSN) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        conn.execute(sql.SQL("CREATE TABLE {} (release text NOT NULL)").format(pointer))
        conn.execute(sql.SQL("INSERT INTO {} VALUES (%s)").format(pointer), (CANDIDATE,))
    active = CANDIDATE
    try:
        search = {name: bm25_search(demo[name]) for name in (BASELINE, CANDIDATE)}
        signatures = {name: release_signature(package) for name, package in packages.items()}
        records = {name: demo[name].records for name in signatures}
        idle = []
        with psycopg.connect(DSN, autocommit=True) as conn:
            for question in questions:
                start = perf_counter()
                _, valid = verified_read(conn, pointer, search, signatures, records, question)
                if not valid:
                    raise ValueError("idle PostgreSQL read did not match the K1 package")
                idle.append((perf_counter() - start) * 1000)

        ready, stop = Barrier(readers + 1, timeout=30), Event()

        def reader(index):
            times, seen, failed, partial = [], Counter(), 0, 0
            with psycopg.connect(DSN, autocommit=True) as conn:
                ready.wait()
                while not stop.is_set():
                    started = perf_counter()
                    try:
                        release, valid = verified_read(conn, pointer, search, signatures, records,
                                                       questions[(index + len(times) + failed) % len(questions)])
                    except (psycopg.Error, KeyError, TypeError):
                        failed += 1
                    else:
                        seen[release] += 1
                        partial += not valid
                        times.append((perf_counter() - started) * 1000)
            return times, seen, failed, partial

        publish = []
        with ThreadPoolExecutor(max_workers=readers) as executor:
            jobs = [executor.submit(reader, i) for i in range(readers)]
            ready.wait()
            begin = perf_counter()
            try:
                for destination in (BASELINE, CANDIDATE, BASELINE, CANDIDATE, BASELINE):
                    start = perf_counter()
                    switch_release(loader, packages, pointer, active, destination)
                    active = destination
                    publish.append(round(perf_counter() - start, 4))
            finally:
                stop.set()
            results = [job.result() for job in jobs]
        seconds = perf_counter() - begin
        samples, releases, failed, partial = [], Counter(), 0, 0
        for times, seen, errors, dirty in results:
            samples.extend(times)
            releases.update(seen)
            failed += errors
            partial += dirty
        return {"status": "VERIFIED", "readers": readers, "publish_transactions": len(publish),
                "publish_seconds": publish, "idle_reads": len(idle), "idle_latency": latency(idle),
                "completed_reads": len(samples), "failed_reads": failed, "partial_or_dirty_reads": partial,
                "reads_by_release": dict(releases), "seconds": round(seconds, 4),
                "qps": round((len(samples) - partial) / seconds, 2), "concurrent_latency": latency(samples),
                "disruption": rate(failed + partial, len(samples) + failed),
                "pass": failed == partial == 0 and set(releases) == {BASELINE, CANDIDATE}}
    finally:
        with psycopg.connect(DSN) as conn:
            conn.execute(sql.SQL("DROP TABLE {}").format(pointer))
            conn.execute(sql.SQL("DROP SCHEMA {}").format(schema))


def run(out: Path, demo: dict, pools: dict, queries: list[dict], rules: dict, repeats: int, readers: int) -> tuple:
    with psycopg.connect(DSN, autocommit=True, connect_timeout=5) as lock:
        if not lock.execute("SELECT pg_try_advisory_lock(hashtext(%s))", ("track_a_cross_track_v1",)).fetchone()[0]:
            raise RuntimeError("another cross-track benchmark holds the store lock")
        postgres_version = lock.execute("SHOW server_version").fetchone()[0].split()[0]
        return run_locked(out, demo, pools, queries, rules, repeats, readers, postgres_version)


def run_locked(out, demo, pools, queries, rules, repeats, readers, postgres_version) -> tuple:
    loader, checker = platform_module("load_k1"), platform_module("k1_store")
    packages = {name: loader.read_package(demo[name].path) for name in (BASELINE, CANDIDATE)}
    local = loader.read_package(demo["local-non-demo-v3"].path)
    with GraphDatabase.driver(NEO4J, auth=NEO4J_AUTH) as driver, driver.session() as session:
        neo4j_version = session.run("CALL dbms.components() YIELD versions RETURN versions[0] AS version").single()["version"]
    if not postgres_version.startswith("16.") or not neo4j_version.startswith("5.26."):
        raise ValueError(f"expected PostgreSQL 16 and Neo4j 5.26; got {postgres_version}, {neo4j_version}")
    paired = {name: sql_rbac(loader, packages[name], local, pools[name], queries, rules, repeats)
              for name in (BASELINE, CANDIDATE)}
    rbac = {"status": "VERIFIED", "pools": {name: raw for name, (raw, _) in paired.items()},
            "guarded_pools": {name: guarded for name, (_, guarded) in paired.items()}}
    print("PostgreSQL role-filter benchmark complete", flush=True)
    store_out = out / "store-runs"
    store_out.mkdir(exist_ok=True)
    restore_out = store_out / "restore"
    restore_out.mkdir(exist_ok=True)
    comparisons = {}
    try:
        for name, replaces in ((BASELINE, CANDIDATE), (CANDIDATE, BASELINE)):
            comparisons[name] = {**run_release(demo[name].path, replaces, store_out),
                                 "postgresql_parity": store_parity(name, packages[name], checker)}
        publication = concurrent_publish(loader, packages, demo, [q["question"] for q in queries], readers)
    finally:
        restored = run_release(demo[BASELINE].path, CANDIDATE, restore_out)
    with psycopg.connect(DSN) as conn:
        present = [row[0] for row in conn.execute("SELECT release FROM k1_releases WHERE release = ANY(%s)",
                                                  ([BASELINE, CANDIDATE],))]
    passed = True
    for report in comparisons.values():
        c = report["counts"]
        parity = report["postgresql_parity"]
        passed &= (c["build events"]["events"] == c["load events"]["events_same"] == 161
                   and c["load events"]["npt"][1] == 28
                   and c["load facts"]["facts"] == c["load facts"]["facts_same"] == 206
                   and parity["pages_rebuilt"]["percent"] == 100
                   and parity["chunk_problems"] == 0 and parity["page_problems"] == 0)
    return rbac, {"status": "VERIFIED", "postgresql_version": postgres_version, "neo4j_version": neo4j_version,
                  "releases": comparisons, "restored_baseline": restored, "demo_releases_present": present,
                  "pass": bool(passed and present == [BASELINE])}, publication
