"""How fast the stores answer on a corpus many times larger than the demo, with the role filter on (plan R6).

    python platform/scale_test.py demo-v3                      # copies of demo-v3 at 1, 5 and 20 times, 30 queries each
    python platform/scale_test.py demo-v3 --scales 1,10,50 --queries 50 --out <file.json>

The synthetic corpus is built inside PostgreSQL from a release the store holds, its vectors and its access labels:
copy i of every file gets a new file ID (and so new IDs for its pages, parents, tables, forms and chunks), the same
text, vectors and labels. Everything goes into its own schema, `scale_test`, which is dropped at the end; the real
tables are only read. Neo4j is not scaled: its regions grow with the number of wells, not with the text.

Measured at each scale, one query at a time (B-F19), with the role `drilling_engineer`:
- `allowed_ids`: the chunk IDs the role may read, from `k1_security` (what an engine builds its pool from);
- `vector_role_ids`: Track B's vector search (graphrag.retrieval.VECTOR_SEARCH, exact cosine) over the role's chunks,
  passed as the `ids` list, top 5;
- `vector_role_join`: the same search with the role filter as a join on `k1_security` inside the query;
- `vector_no_filter`: the same search over every chunk, for comparison;
- `vector_role_ids_well`: the role search narrowed to one well, as a question naming a well is;
- `read_chunks`: reading the whole release's chunks, as `engine_from_stores` does at start (once per scale).
Each query vector is a stored chunk's vector, so no embedding server is needed. Reports p50, p95 and max in ms.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform as host
import statistics
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import psycopg  # noqa: E402

from graphrag.retrieval import VECTOR_SEARCH  # noqa: E402

DSN = os.environ.get("BACKEND_DSN", "postgresql://kg:platform-dev@127.0.0.1:5434/kg")
SCHEMA = "scale_test"
ROLE = "drilling_engineer"
MODEL = "qwen3-embedding-0.6b"

# Copy `n` of the source release into the scale schema. %(src)s is the release, %(n)s the copy number. A new file ID
# is f + 16 hex digits of md5(copy, old ID); every other ID is that plus the old ID's tail after the file ID.
COPY = [
    """INSERT INTO files (file_id, release, doc_id, document_type, sha256, page_count, record)
       SELECT 'f' || substr(md5(%(n)s || f.file_id), 1, 16), 'scale', f.doc_id || '-copy' || %(n)s, f.document_type,
              substr(md5(%(n)s || f.file_id), 1, 16) || repeat('0', 48), f.page_count, f.record
       FROM public.files f WHERE f.release = %(src)s""",
    """INSERT INTO pages (page_id, file_id, page, status, filtered_text_sha256, record)
       SELECT n.id || substr(p.page_id, 18), n.id, p.page, p.status, p.filtered_text_sha256, p.record
       FROM public.pages p JOIN ids n ON n.old = p.file_id""",
    """INSERT INTO parents (parent_id, file_id, type, pages, document_type, record)
       SELECT n.id || substr(p.parent_id, 18), n.id, p.type, p.pages, p.document_type, p.record
       FROM public.parents p JOIN ids n ON n.old = p.file_id""",
    """INSERT INTO k1_tables (table_id, file_id, logical_id, pages, num_rows, num_cols, record)
       SELECT n.id || substr(t.table_id, 18), n.id, t.logical_id, t.pages, t.num_rows, t.num_cols, t.record
       FROM public.k1_tables t JOIN ids n ON n.old = t.file_id""",
    """INSERT INTO forms (form_id, file_id, page, verified, record)
       SELECT n.id || substr(x.form_id, 18), n.id, x.page, x.verified, x.record
       FROM public.forms x JOIN ids n ON n.old = x.file_id""",
    """INSERT INTO chunks (chunk_id, parent_id, file_id, table_id, form_id, type, child_index, seq, page, pages, text,
                           sha256, quality, well, report_date, record)
       SELECT n.id || substr(c.chunk_id, 18), n.id || substr(c.parent_id, 18), n.id,
              n.id || substr(c.table_id, 18), n.id || substr(c.form_id, 18), c.type, c.child_index,
              c.seq + %(n)s * 1000000, c.page, c.pages, c.text, c.sha256, c.quality, c.well, c.report_date, c.record
       FROM public.chunks c JOIN ids n ON n.old = c.file_id""",
    """INSERT INTO chunk_vectors (chunk_id, embedding_model, embedding, file_id, document_type, well, report_date)
       SELECT n.id || substr(v.chunk_id, 18), v.embedding_model, v.embedding, n.id, v.document_type, v.well,
              v.report_date
       FROM public.chunk_vectors v JOIN ids n ON n.old = v.file_id WHERE v.embedding_model = %(model)s""",
    """INSERT INTO k1_security (release, record_type, file_id, record_id, page, sensitivity, allowed_roles,
                                whole_document_roles, decision, record)
       SELECT 'scale', s.record_type, n.id, CASE WHEN s.record_id IS NULL THEN NULL ELSE n.id || substr(s.record_id, 18) END,
              s.page, s.sensitivity, s.allowed_roles, s.whole_document_roles, s.decision, s.record
       FROM public.k1_security s JOIN ids n ON n.old = s.file_id WHERE s.release = %(src)s""",
]

ROLE_JOIN_SEARCH = """
SELECT v.chunk_id, v.embedding <=> %(query)s::vector AS distance
FROM chunk_vectors v JOIN k1_security s ON s.release = 'scale' AND s.record_type = 'chunk' AND s.record_id = v.chunk_id
WHERE v.embedding_model = %(model)s AND %(role)s = ANY (s.allowed_roles)
ORDER BY distance, v.chunk_id
LIMIT %(k)s
"""


def build(cur, source: str, copies: range) -> None:
    """Add copies to the scale schema (which already holds the earlier ones)."""
    for n in copies:
        cur.execute("CREATE TEMP TABLE IF NOT EXISTS ids (old text, id text)")
        cur.execute("TRUNCATE ids")
        cur.execute("INSERT INTO ids SELECT file_id, 'f' || substr(md5(%(n)s || file_id), 1, 16) FROM public.files "
                    "WHERE release = %(src)s", {"n": str(n), "src": source})
        for sql in COPY:
            cur.execute(sql, {"n": str(n), "src": source, "model": MODEL})
    cur.execute("ANALYZE")


def timed(cur, sql: str, params: dict, repeat: int) -> dict:
    times = []
    for _ in range(repeat):
        started = time.perf_counter()
        cur.execute(sql, params)
        cur.fetchall()
        times.append((time.perf_counter() - started) * 1000)
    times.sort()
    return {"p50_ms": round(statistics.median(times), 1), "p95_ms": round(times[max(0, int(0.95 * len(times)) - 1)], 1),
            "max_ms": round(times[-1], 1), "n": len(times)}


def measure(cur, queries: list[str], well: str | None) -> dict:
    """One pass of every query at the current scale; each query vector is used once per kind."""
    cur.execute("SELECT count(*) FROM chunks")
    chunks = cur.fetchone()[0]
    allowed_sql = ("SELECT record_id FROM k1_security WHERE release = 'scale' AND record_type = 'chunk' "
                   "AND %(role)s = ANY (allowed_roles)")
    cur.execute(allowed_sql, {"role": ROLE})
    allowed = [r[0] for r in cur.fetchall()]
    cur.execute("SELECT chunk_id FROM chunks")
    every = [r[0] for r in cur.fetchall()]
    out = {"chunks": chunks, "allowed_for_role": len(allowed),
           "allowed_ids": timed(cur, allowed_sql, {"role": ROLE}, len(queries))}

    def search(name: str, sql: str, extra: dict) -> None:
        times = []
        for q in queries:
            t = timed(cur, sql, {"query": q, "model": MODEL, "k": 5, "well": None, "report_date": None, **extra}, 1)
            times.append(t["p50_ms"])
        times.sort()
        out[name] = {"p50_ms": round(statistics.median(times), 1),
                     "p95_ms": round(times[max(0, int(0.95 * len(times)) - 1)], 1), "max_ms": round(times[-1], 1),
                     "n": len(times)}

    search("vector_role_ids", VECTOR_SEARCH, {"ids": allowed})
    search("vector_role_join", ROLE_JOIN_SEARCH, {"role": ROLE})
    search("vector_no_filter", VECTOR_SEARCH, {"ids": every})
    if well:
        search("vector_role_ids_well", VECTOR_SEARCH, {"ids": allowed, "well": well})
    started = time.perf_counter()
    cur.execute("SELECT c.record FROM chunks c JOIN files f USING (file_id) WHERE f.release = 'scale' ORDER BY c.seq")
    cur.fetchall()
    out["read_chunks_s"] = round(time.perf_counter() - started, 2)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("release", help="a release the store holds, with vectors and labels")
    parser.add_argument("--scales", default="1,5,20", help="copies of the release to measure at, increasing")
    parser.add_argument("--queries", type=int, default=30, help="query vectors per measurement")
    parser.add_argument("--well", default="AK-3", help="well for the narrowed search")
    parser.add_argument("--dsn", default=DSN)
    parser.add_argument("--out", type=Path, help="write the report here as JSON")
    parser.add_argument("--keep", action="store_true", help="keep the scale_test schema afterwards")
    args = parser.parse_args(argv)
    scales = [int(x) for x in args.scales.split(",")]
    if scales != sorted(set(scales)) or scales[0] < 1:
        parser.error("--scales must be increasing whole numbers from 1")
    report = {"release": args.release, "role": ROLE, "model": MODEL, "queries": args.queries, "scales": [],
              "started_at": datetime.now(timezone.utc).isoformat(),
              "machine": f"{host.system()} {host.machine()}, {os.cpu_count()} CPUs"}
    with psycopg.connect(args.dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM k1_security_sources WHERE release = %s", (args.release,))
        if cur.fetchone() is None:
            print(f"the store holds no labels for {args.release}: run platform/load_security.py first", file=sys.stderr)
            return 1
        cur.execute("SELECT count(*) FROM chunk_vectors v JOIN files f USING (file_id) WHERE f.release = %s "
                    "AND v.embedding_model = %s", (args.release, MODEL))
        if cur.fetchone()[0] == 0:
            print(f"the store holds no {MODEL} vectors for {args.release}", file=sys.stderr)
            return 1
        cur.execute("SHOW server_version")
        report["postgres"] = cur.fetchone()[0]
        cur.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        report["pgvector"] = cur.fetchone()[0]
        cur.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        cur.execute(f"CREATE SCHEMA {SCHEMA}")
        try:
            cur.execute(f"SET search_path = {SCHEMA}, public")
            cur.execute((HERE / "sql/001_k1.sql").read_text(encoding="utf-8").replace(
                "CREATE EXTENSION IF NOT EXISTS vector;", ""))
            cur.execute((HERE / "sql/004_security.sql").read_text(encoding="utf-8"))
            cur.execute("INSERT INTO k1_releases (release, schema_version, manifest, sha256sums_sha256) "
                        "VALUES ('scale', 'synthetic', '{}', repeat('0', 64))")
            cur.execute("INSERT INTO k1_security_sources (release, sidecars_manifest, security_sha256, rows) "
                        "VALUES ('scale', '{}', repeat('0', 64), 0)")
            cur.execute("SELECT v.embedding::text FROM public.chunk_vectors v JOIN public.files f USING (file_id) "
                        "WHERE f.release = %s AND v.embedding_model = %s ORDER BY md5(v.chunk_id) LIMIT %s",
                        (args.release, MODEL, args.queries))
            queries = [r[0] for r in cur.fetchall()]
            held = 0
            for scale in scales:
                started = time.perf_counter()
                build(cur, args.release, range(held, scale))
                built_s = round(time.perf_counter() - started, 1)
                held = scale
                result = {"scale": scale, "build_s": built_s, **measure(cur, queries, args.well)}
                report["scales"].append(result)
                print(f"x{scale}: {result['chunks']} chunks ({result['allowed_for_role']} for {ROLE}); vector search "
                      f"with the role filter p50 {result['vector_role_ids']['p50_ms']} ms, "
                      f"p95 {result['vector_role_ids']['p95_ms']} ms; as a join p95 "
                      f"{result['vector_role_join']['p95_ms']} ms; no filter p95 {result['vector_no_filter']['p95_ms']} ms; "
                      f"reading every chunk {result['read_chunks_s']} s", flush=True)
        finally:
            if not args.keep:
                cur.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
