"""Load Track A's record-level access labels into PostgreSQL and Neo4j, and check that no role sees more than its
labels allow (plan §7.1 R1, D-71; Track A's RFC-K1-v1.1-RBAC-and-Provenance.md §2.2 and §3).

    python platform/load_security.py data/interim/k1/demo-v3                     # labels from data/interim/qa/demo-v3
    python platform/load_security.py data/interim/k1/demo-v3 --sidecars <dir>

Track A writes the labels with `python -m graph_builder.corpus sidecars --release <release>` (PYTHONPATH=src). They
are never committed. Steps, each of which stops the load on any difference:
1. verify the sidecars as RFC §2.2 says (fail closed): the manifest validates against its schema, is bound to this
   release's SHA256SUMS and manifest identity, and states the label file's SHA-256 and row count; every row validates
   against k1-security/1 and names this release; no two rows share a key;
2. PostgreSQL, one transaction (platform/sql/004_security.sql): the store must hold this very build of the release;
   the release's labels are replaced; read back, every file, page, parent, table, form and chunk of the release in
   the store has exactly one label, no label names a record the store does not hold, and the roles read back equal
   the file's;
3. Neo4j, one transaction: `allowed_roles` and `sensitivity` on every Chunk, and on every Fact, Event and
   CasingString from the chunks they were read from. A node built from several chunks gets the roles that may read
   all of them (the intersection), which is Track B's rule (graphrag/rbac.py `filter_facts`, `filter_events`). A
   chunk with no label gives no role, so a node built from it is hidden from everyone. Read back equal;
4. the leak check, per role: the chunks PostgreSQL returns through the label join, and the facts and events Neo4j
   returns through `$role IN n.allowed_roles`, are exactly those Track B's AccessPolicy (built from the same
   verified rows) lets the role read. A record visible beyond its labels counts as a leak; the load fails on any.

A reload of the release (platform/run_release.py) deletes its labels with it, and a reload of the event or fact region
removes the graph labels with the nodes: until the labels are loaded again, every record is hidden. Connection
settings come from BACKEND_DSN, NEO4J_URI, NEO4J_USER and NEO4J_PASSWORD.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import psycopg  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402

from load_events_neo4j import DSN, PASSWORD, URI, USER, CheckFailed  # noqa: E402

SQL = HERE / "sql/004_security.sql"
SIDECARS = ROOT / "data/interim/qa"
SCHEMAS = ROOT / "configs/corpus/sidecar_schemas"
ACCESS = ROOT / "configs/corpus/access_control.json"
LABEL_FILE = "security_metadata.jsonl"
TYPES = ("file", "page", "parent", "table", "form", "chunk")
GRAPH_LABELS = ("Chunk", "Fact", "Event", "CasingString")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


def tiers() -> dict[str, int]:
    """Tier name -> rank, from Track A's access-control configuration."""
    return {t["tier"]: t["rank"] for t in json.loads(ACCESS.read_text(encoding="utf-8"))["tiers"]}


def all_roles() -> list[str]:
    return sorted({r for t in json.loads(ACCESS.read_text(encoding="utf-8"))["tiers"] for r in t["allowed_roles"]})


def key(row: dict) -> tuple:
    return (row["record_type"], row["file_id"], row.get("record_id"), row.get("page"))


# 1. Verify -----------------------------------------------------------------------------------------------------------

def verify(release: Path, sidecars: Path) -> tuple[dict, list[dict], str]:
    """The sidecar manifest, the label rows and the label file's SHA-256, after RFC §2.2's checks; raises
    CheckFailed naming the first failure. Nothing is loaded from a folder that fails."""
    from jsonschema import Draft202012Validator
    manifest_path, labels_path = sidecars / "sidecars-manifest.json", sidecars / LABEL_FILE
    for path in (manifest_path, labels_path, release / "SHA256SUMS", release / "manifest.json"):
        if not path.is_file():
            raise CheckFailed(f"no {path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    schema = json.loads((SCHEMAS / "sidecars_manifest.schema.json").read_text(encoding="utf-8"))
    error = next(iter(Draft202012Validator(schema).iter_errors(manifest)), None)
    if error is not None:
        raise CheckFailed(f"sidecars-manifest.json does not validate: {error.message[:200]}")
    bound, identity = manifest["release"], json.loads((release / "manifest.json").read_text(encoding="utf-8"))["identity"]
    if bound.get("sha256sums_sha256") != sha256_file(release / "SHA256SUMS"):
        raise CheckFailed("the sidecars were written for another build: SHA256SUMS digest differs")
    if bound.get("manifest_identity") != identity:
        raise CheckFailed("the sidecars were written for another build: manifest identity differs")
    stated = (manifest.get("files") or {}).get(LABEL_FILE) or {}
    digest = sha256_file(labels_path)
    if stated.get("sha256") != digest:
        raise CheckFailed(f"{LABEL_FILE} differs from the SHA-256 its manifest states")
    rows = [json.loads(line) for line in labels_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if stated.get("rows") != len(rows):
        raise CheckFailed(f"{LABEL_FILE} holds {len(rows)} rows, its manifest states {stated.get('rows')}")
    validator = Draft202012Validator(json.loads((SCHEMAS / "security_metadata.schema.json").read_text(encoding="utf-8")))
    known = tiers()
    for n, row in enumerate(rows, 1):
        error = next(iter(validator.iter_errors(row)), None)
        if error is not None:
            raise CheckFailed(f"{LABEL_FILE} line {n} does not validate: {error.message[:200]}")
        if row["release_identity"] != identity:
            raise CheckFailed(f"{LABEL_FILE} line {n} names another release")
        if row["sensitivity"] not in known:
            raise CheckFailed(f"{LABEL_FILE} line {n}: unknown tier {row['sensitivity']}")
    twice = [k for k, n in Counter(key(r) for r in rows).items() if n > 1]
    if twice:
        raise CheckFailed(f"{len(twice)} records have more than one label, e.g. {twice[0]}")
    return manifest, rows, digest


# 2. PostgreSQL -------------------------------------------------------------------------------------------------------

STORE_KEYS = {   # every record of a release in the store, as (record_type, file_id, record_id, page)
    "file": "SELECT 'file', f.file_id, f.file_id, NULL::int FROM files f WHERE f.release = %(r)s",
    "page": "SELECT 'page', p.file_id, NULL::text, p.page FROM pages p JOIN files f USING (file_id) WHERE f.release = %(r)s",
    "parent": "SELECT 'parent', x.file_id, x.parent_id, NULL::int FROM parents x JOIN files f USING (file_id) WHERE f.release = %(r)s",
    "table": "SELECT 'table', x.file_id, x.table_id, NULL::int FROM k1_tables x JOIN files f USING (file_id) WHERE f.release = %(r)s",
    "form": "SELECT 'form', x.file_id, x.form_id, NULL::int FROM forms x JOIN files f USING (file_id) WHERE f.release = %(r)s",
    "chunk": "SELECT 'chunk', x.file_id, x.chunk_id, NULL::int FROM chunks x JOIN files f USING (file_id) WHERE f.release = %(r)s",
}


def load_postgres(cur, release: str, manifest: dict, rows: list[dict], digest: str) -> dict:
    """Replace the release's labels and read them back; raises CheckFailed (the caller's transaction rolls back)."""
    cur.execute(SQL.read_text(encoding="utf-8"))
    cur.execute("SELECT sha256sums_sha256 FROM k1_releases WHERE release = %s", (release,))
    held = cur.fetchone()
    if held is None:
        raise CheckFailed(f"the store holds no release {release}: load it first (platform/run_release.py)")
    if held[0] != manifest["release"]["sha256sums_sha256"]:
        raise CheckFailed(f"the store holds another build of {release} than the one the labels were written for")
    cur.execute("DELETE FROM k1_security_sources WHERE release = %s", (release,))
    cur.execute("INSERT INTO k1_security_sources (release, sidecars_manifest, security_sha256, rows) "
                "VALUES (%s, %s, %s, %s)", (release, Jsonb(manifest), digest, len(rows)))
    cur.executemany(
        "INSERT INTO k1_security (release, record_type, file_id, record_id, page, sensitivity, allowed_roles, "
        "whole_document_roles, decision, record) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        [(release, r["record_type"], r["file_id"], r.get("record_id"), r.get("page"), r["sensitivity"],
          sorted(r["allowed_roles"]), sorted(r["whole_document_roles"]) if r.get("whole_document_roles") else None,
          r["decision"], Jsonb(r)) for r in rows])
    # Read back.
    cur.execute("SELECT record_type, file_id, record_id, page, allowed_roles FROM k1_security WHERE release = %s",
                (release,))
    stored = {(t, f, i, p): sorted(roles) for t, f, i, p, roles in cur.fetchall()}
    expected = {key(r): sorted(r["allowed_roles"]) for r in rows}
    if stored != expected:
        wrong = next(k for k in set(stored) | set(expected) if stored.get(k) != expected.get(k))
        raise CheckFailed(f"labels read back differ from the file, e.g. {wrong}")
    store_keys: set[tuple] = set()
    for sql in STORE_KEYS.values():
        cur.execute(sql, {"r": release})
        store_keys |= {tuple(r) for r in cur.fetchall()}
    unlabelled, unknown = store_keys - set(expected), set(expected) - store_keys
    if unlabelled:
        raise CheckFailed(f"{len(unlabelled)} records in the store have no label, e.g. {sorted(unlabelled)[0]}")
    if unknown:
        raise CheckFailed(f"{len(unknown)} labels name records the store does not hold, e.g. {sorted(unknown, key=str)[0]}")
    by_type = Counter(r["record_type"] for r in rows)
    by_tier = Counter(r["sensitivity"] for r in rows if r["record_type"] == "chunk")
    return {"labels": len(rows), "by_type": {t: by_type[t] for t in TYPES}, "chunks_by_tier": dict(sorted(by_tier.items())),
            "unlabelled": 0, "unknown": 0}


# 3. Neo4j ------------------------------------------------------------------------------------------------------------

READ_SOURCES = """
MATCH (n:Fact) OPTIONAL MATCH (n)-[:FROM]->(c:Chunk)
WITH n, collect(c.chunk_id) AS chunks OPTIONAL MATCH (w:Well)-[:HAS_FACT]->(n)
RETURN 'Fact' AS label, n.fact_id AS key, chunks, w.name AS well, n.property AS property, n.context AS context
UNION ALL
MATCH (n:Event) OPTIONAL MATCH (n)-[:FROM]->(c:Chunk)
RETURN 'Event' AS label, n.event_id AS key, collect(c.chunk_id) AS chunks, null AS well, null AS property, null AS context
UNION ALL
MATCH (n:Chunk) RETURN 'Chunk' AS label, n.chunk_id AS key, [n.chunk_id] AS chunks, null AS well, null AS property,
  null AS context
UNION ALL
MATCH (w:Well)-[:HAS_CASING]->(n:CasingString)
RETURN 'CasingString' AS label, n.casing_id AS key, [] AS chunks, w.name AS well, n.casing_size_in AS property,
  null AS context
"""

KEYS = {"Chunk": "chunk_id", "Fact": "fact_id", "Event": "event_id", "CasingString": "casing_id"}


def combine(labels: list[tuple[frozenset[str], str] | None], rank: dict[str, int]) -> tuple[list[str], str | None]:
    """Roles and tier of a node built from several records: the roles that may read all of them, and the most
    restrictive tier. Any unlabelled source, or none at all, gives no role and no tier (deny)."""
    if not labels or any(x is None for x in labels):
        return [], None
    roles = frozenset.intersection(*(roles for roles, _ in labels))
    return sorted(roles), max((tier for _, tier in labels), key=rank.__getitem__)


def graph_labels(sources: list[dict], chunk_labels: dict[str, tuple[frozenset[str], str]]) -> dict[tuple, dict]:
    """(label, key) -> {allowed_roles, sensitivity} for every node READ_SOURCES returns. A casing string takes the
    facts of its well that name its size (graphrag.factgraph builds it from them)."""
    rank, out = tiers(), {}
    for s in sources:
        if s["label"] != "CasingString":
            roles, tier = combine([chunk_labels.get(c) for c in s["chunks"]], rank)
            out[(s["label"], s["key"])] = {"allowed_roles": roles, "sensitivity": tier}
    for s in (s for s in sources if s["label"] == "CasingString"):
        facts = [f for f in sources if f["label"] == "Fact" and f["well"] == s["well"]
                 and str(f["property"] or "").startswith("casing_")
                 and str(json.loads(f["context"] or "{}").get("casing_size_in")) == str(s["property"])]
        labels = [(frozenset(out[("Fact", f["key"])]["allowed_roles"]), out[("Fact", f["key"])]["sensitivity"])
                  if out[("Fact", f["key"])]["sensitivity"] else None for f in facts]
        roles, tier = combine(labels, rank)
        out[("CasingString", s["key"])] = {"allowed_roles": roles, "sensitivity": tier}
    return out


def label_graph(tx, chunk_labels: dict[str, tuple[frozenset[str], str]]) -> dict:
    """Write and read back the labels of every Chunk, Fact, Event and CasingString node."""
    sources = [r.data() for r in tx.run(READ_SOURCES)]
    labels = graph_labels(sources, chunk_labels)
    for label in GRAPH_LABELS:
        rows = [{"key": k, **v} for (l, k), v in labels.items() if l == label]
        tx.run(f"UNWIND $rows AS row MATCH (n:{label} {{{KEYS[label]}: row.key}}) "
               "SET n.allowed_roles = row.allowed_roles, n.sensitivity = row.sensitivity", rows=rows).consume()
    back = {}
    for label in GRAPH_LABELS:
        for r in tx.run(f"MATCH (n:{label}) RETURN n.{KEYS[label]} AS key, n.allowed_roles AS roles, "
                        "n.sensitivity AS tier"):
            back[(label, r["key"])] = {"allowed_roles": list(r["roles"]) if r["roles"] is not None else None,
                                       "sensitivity": r["tier"]}
    if back != labels:
        wrong = next(k for k in set(back) | set(labels) if back.get(k) != labels.get(k))
        raise CheckFailed(f"graph labels read back differ, e.g. {wrong}: {back.get(wrong)} != {labels.get(wrong)}")
    counts = Counter(l for l, _ in labels)
    hidden = Counter(l for (l, _), v in labels.items() if not v["allowed_roles"])
    return {"nodes": {l: counts[l] for l in GRAPH_LABELS}, "hidden_from_all": {l: hidden[l] for l in GRAPH_LABELS}}


# 4. Leak check -------------------------------------------------------------------------------------------------------

def leak_check(dsn: str, driver, release: str, rows: list[dict]) -> dict:
    """Per role: what the stores return under the role filter against what Track B's AccessPolicy allows (the
    graph is not looked at when `driver` is None).
    Returns {role: {chunks, facts, events, leaks, missing}}; a leak is a record returned that the policy hides,
    missing is one the policy allows that the store does not return."""
    from graphrag.rbac import AccessPolicy
    policy = AccessPolicy.from_rows(rows, verified=True)
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT c.chunk_id FROM chunks c JOIN files f USING (file_id) WHERE f.release = %s", (release,))
        store_chunks = {r[0] for r in cur.fetchall()}
        result = {}
        for role in all_roles():
            cur.execute("SELECT c.chunk_id FROM chunks c JOIN files f USING (file_id) JOIN k1_security s "
                        "ON s.release = f.release AND s.record_type = 'chunk' AND s.record_id = c.chunk_id "
                        "WHERE f.release = %s AND %s = ANY (s.allowed_roles)", (release, role))
            seen = {r[0] for r in cur.fetchall()}
            allowed = {c for c in store_chunks if policy.can_read_chunk(c, role)}
            result[role] = {"chunks": len(seen), "leaks": len(seen - allowed), "missing": len(allowed - seen)}
    if driver is None:
        return result
    sources = {}
    for label in ("Fact", "Event"):
        sources[label] = {r["key"]: r["chunks"] for r in driver.execute_query(
            f"MATCH (n:{label}) OPTIONAL MATCH (n)-[:FROM]->(c:Chunk) "
            f"RETURN n.{KEYS[label]} AS key, collect(c.chunk_id) AS chunks").records}
    for role in all_roles():
        for label in ("Fact", "Event"):
            seen = {r["key"] for r in driver.execute_query(
                f"MATCH (n:{label}) WHERE $role IN n.allowed_roles RETURN n.{KEYS[label]} AS key", role=role).records}
            allowed = {k for k, chunks in sources[label].items()
                       if chunks and all(policy.can_read_chunk(c, role) for c in chunks)}
            result[role][label.lower() + "s"] = len(seen)
            result[role]["leaks"] += len(seen - allowed)
            result[role]["missing"] += len(allowed - seen)
    return result


# Together ------------------------------------------------------------------------------------------------------------

def load(release_dir: Path, sidecars: Path | None = None, dsn: str = DSN, uri: str = URI, user: str = USER,
         password: str = PASSWORD, graph: bool = True) -> dict:
    """Steps 1 to 4 for one release; raises CheckFailed on any failure, after rolling back the store it was in.
    `graph=False` leaves Neo4j alone (steps 1, 2 and the PostgreSQL half of 4)."""
    from neo4j import GraphDatabase
    release = release_dir.name
    sidecars = sidecars or SIDECARS / release
    manifest, rows, digest = verify(release_dir, sidecars)
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:   # an exception inside rolls the load back
        postgres = load_postgres(cur, release, manifest, rows, digest)
    chunk_labels = {r["record_id"]: (frozenset(r["allowed_roles"]), r["sensitivity"])
                    for r in rows if r["record_type"] == "chunk"}
    labelled = None
    if graph:
        with GraphDatabase.driver(uri, auth=(user, password), notifications_min_severity="OFF") as driver:
            driver.verify_connectivity()
            with driver.session() as session:
                labelled = session.execute_write(label_graph, chunk_labels)
            leaks = leak_check(dsn, driver, release, rows)
    else:
        leaks = leak_check(dsn, None, release, rows)
    bad = {role: r for role, r in leaks.items() if r["leaks"] or r["missing"]}
    if bad:
        raise CheckFailed(f"the role filter differs from the labels: {bad}")
    return {"release": release, "sidecars": str(sidecars), "postgres": postgres, "graph": labelled, "roles": leaks,
            "leaks": 0}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("release", type=Path, help="K1 release folder (the one holding manifest.json)")
    parser.add_argument("--sidecars", type=Path, help="Track A's sidecar folder (default data/interim/qa/<release>)")
    args = parser.parse_args(argv)
    try:
        summary = load(args.release.resolve(), args.sidecars)
    except CheckFailed as failure:
        print(f"labels not loaded: {failure}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
