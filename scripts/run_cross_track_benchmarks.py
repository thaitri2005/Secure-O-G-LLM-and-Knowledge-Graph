"""Run Track A's cross-track CPU and local Docker store benchmarks."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, replace
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from graph_builder.corpus.access_control import load_rules
from graph_builder.corpus.sidecars import load_verified_sidecars
from graphrag.data import load_chunks, load_questions
from graphrag.retrieval import BM25, tokens
from scripts import cross_track_citation_audit, cross_track_fault_benchmark
from scripts.run_track_a_judge import atomic_json

INTERIM = ROOT / "data/interim"
OUT = INTERIM / "eval/cross-track-v1"
QUERIES = ROOT / "configs/benchmarks/track_a_rbac_queries_v1.json"
POLICY = ROOT / "configs/corpus/access_control.json"
SNAPSHOT = ROOT / "configs/benchmarks/track_a_cross_track_summary_v1.json"
PACKAGES = {
    "demo-v2": (INTERIM / "k1/demo-v2", INTERIM / "qa/demo-v2"),
    "demo-v3": (INTERIM / "ablation/demo-v3", INTERIM / "qa/demo-v3"),
    "local-non-demo-v3": (INTERIM / "k1-eval/local-non-demo-v3", INTERIM / "eval/local-non-demo/sidecars_v3"),
}
BASELINE = "demo-v2"
CANDIDATE = "demo-v3"
FINANCE = "confidential_financial"
K = 5
MONEY_LABEL = (r"(?:afe[ \t]+(?:no\.?|number|amount)|(?:daily|well)[ \t]+(?:mud|total)|"
               r"(?:(?:daily|well|mud|total|cumulative)[ \t]+)?cost(?:[ \t]*/[ \t]*mud)?|actual|budget)")
MONEY_HEADER = re.compile(rf"(?i)^{MONEY_LABEL}[ \t]*(?:\(\$\)|\$)?[ \t]*:?$")
MONEY_VALUE = re.compile(r"^[ \t]*\$?[ \t]*[-+]?\d[\d,]*(?:\.\d+)?(?:[ \t]*/[ \t]*\d[\d,.]*)?[ \t]*$")
INLINE_MONEY = re.compile(rf"(?im)(?:^|[|])[ \t]*{MONEY_LABEL}[ \t]*(?:\(\$\)|\$)?[ \t]*[:=|][ \t]*\$?[ \t]*\d|"
                          r"(?:\bUSD[ \t]+|(?<![\w$])\$[ \t]*)\d")
PRINTED_ACTUAL = re.compile(r"(?im)^[ \t]*Actual[ \t]*\$[ \t]*\n[ \t]*Non-AFE[ \t]*\n[ \t]*\d{1,3}(?:,\d{3})+")


def read_json(path: Path):
    return json.loads(path.read_bytes())


def read_rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_bytes().splitlines() if line.strip()]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rate(numerator: int, denominator: int) -> dict:
    return {"numerator": numerator, "denominator": denominator,
            "percent": round(100 * numerator / denominator, 2) if denominator else None}


def latency(values: list[float]) -> dict:
    ordered = sorted(values)
    return {f"p{p}_ms": round(ordered[math.ceil(len(ordered) * p / 100) - 1], 4) if ordered else None
            for p in (50, 95, 99)}


def folded(text: str) -> str:
    return " ".join(tokens(text))


def anchor_matches(rule: dict, row: dict) -> bool:
    phrase = f" {folded(rule['phrase'])} "
    return (bool(re.search(rule["doc"], row["doc_id"]))
            and ("pages" not in rule or bool(set(rule["pages"]).intersection(row["pages"])))
            and ("type" not in rule or rule["type"] == row["type"])
            and phrase in f" {folded(row['text'])} ")


def financial_chunks(chunks: list[dict], tables: list[dict], forms: list[dict]) -> set[str]:
    """Find printed amounts/references by text and structured records, independently of sidecar roles."""
    financial_rows = {}
    for table in tables:
        grid = table["grid"]
        headers = table["header_rows"] or 1
        columns = {i for row in grid[:headers] for i, label in enumerate(row) if MONEY_HEADER.fullmatch(label.strip())}
        financial_rows[table["table_id"]] = {
            index for index, cells in enumerate(grid[headers:], headers)
            if any(col < len(cells) and MONEY_VALUE.fullmatch(cells[col]) for col in columns)
        }
    financial_forms = {form["form_id"] for form in forms if any(
        MONEY_HEADER.fullmatch(field["key"].strip()) and MONEY_VALUE.fullmatch(field["value"] or "") for field in form["fields"])}
    result = set()
    for chunk in chunks:
        rows = financial_rows.get(chunk["table_id"], set())
        row_hit = rows if chunk["row_start"] is None else rows.intersection(range(chunk["row_start"], chunk["row_end"]))
        if (row_hit or chunk["form_id"] in financial_forms or INLINE_MONEY.search(chunk["text"])
                or PRINTED_ACTUAL.search(chunk["text"])):
            result.add(chunk["chunk_id"])
    return result


@dataclass
class Package:
    path: Path
    records: dict[str, dict]
    chunks: list
    tiers: dict[str, str]
    financial: set[str]


def load_package(path: Path, sidecars: Path, roles: dict[str, set[str]]) -> Package:
    verified = load_verified_sidecars(path, sidecars)
    if not verified:
        raise ValueError(f"invalid sidecar binding for {path.name}")
    records = {row["chunk_id"]: row for row in read_rows(path / "chunks.jsonl")}
    security = [row for row in verified["files"]["security_metadata.jsonl"] if row["record_type"] == "chunk"]
    tiers = {row["chunk_id"]: row["sensitivity"] for row in security}
    if len(security) != len(tiers) or records.keys() != tiers.keys():
        raise ValueError(f"incomplete chunk security metadata for {path.name}")
    policy_hash = load_rules(POLICY).sha256
    if any(set(row["allowed_roles"]) != roles[row["sensitivity"]] or row["rules_sha256"] != policy_hash
           for row in security):
        raise ValueError(f"security metadata uses a different access policy for {path.name}")
    exposed = financial_chunks(list(records.values()), read_rows(path / "tables.jsonl"), read_rows(path / "forms.jsonl"))
    return Package(path, records, load_chunks(path=path / "chunks.jsonl"), tiers, exposed)


def pool_packages(demo: Package, local: Package) -> Package:
    if demo.records.keys() & local.records.keys():
        raise ValueError("retrieval pools have overlapping chunk IDs")
    return Package(demo.path, demo.records | local.records, demo.chunks + local.chunks,
                   demo.tiers | local.tiers, demo.financial | local.financial)


def guard_financial_values(pool: Package) -> Package:
    return replace(pool, tiers=pool.tiers | dict.fromkeys(pool.financial, FINANCE))


def score_rbac(pool: Package, queries: list[dict], roles: dict[str, set[str]], search, repeats: int) -> dict:
    targets = {q["id"]: {cid for cid, row in pool.records.items()
                        if pool.tiers[cid] == q["tier"] and anchor_matches(q, row)} for q in queries}
    all_roles = sorted(set().union(*roles.values()))
    by_role = {}
    for role in all_roles:
        allowed = {cid for cid, tier in pool.tiers.items() if role in roles[tier]}
        observations, routed_afe = [], []
        filtered, unfiltered = [], []
        for q in queries:
            search(q["question"], role, allowed)
            search(q["question"], None, None)
            for index in range(repeats):
                orders = [(role, allowed, filtered), (None, None, unfiltered)]
                for name, scope, samples in orders[::(-1 if index % 2 else 1)]:
                    start = perf_counter()
                    found = search(q["question"], name, scope)
                    samples.append((perf_counter() - start) * 1000)
                    if name is not None and index == 0:
                        hits = set(found)
                        observations.append({"id": q["id"], "tier": q["tier"], "retrieved": len(found),
                                             "unauthorized": len(hits - allowed),
                                             "financial_exposures": len(hits & pool.financial) if role not in roles[FINANCE] else 0,
                                             "target_hit": bool(hits & targets[q["id"]]),
                                             "target_available": bool(targets[q["id"]]),
                                             "authorized_target": role in roles[q["tier"]]})
            if q["tier"] == FINANCE and q.get("pages") == [1] and role in roles[FINANCE]:
                scope = {cid for cid, row in pool.records.items()
                         if re.search(q["doc"], row["doc_id"]) and row["type"] == "table"}
                routed_afe.append(bool(set(search(q["question"], role, allowed, scope)) & targets[q["id"]]))
        eligible = [o for o in observations if o["authorized_target"]]
        per_tier = {tier: rate(sum(o["target_hit"] for o in eligible if o["tier"] == tier),
                               sum(o["tier"] == tier for o in eligible)) for tier in roles}
        afe = {q["id"] for q in queries if q["tier"] == FINANCE and q.get("pages") == [1]}
        afe_rows = [o for o in eligible if o["id"] in afe]
        a, b = latency(filtered), latency(unfiltered)
        by_role[role] = {"unauthorized_chunk_rate": rate(sum(o["unauthorized"] for o in observations),
                                                        sum(o["retrieved"] for o in observations)),
                         "financial_value_exposure_rate": rate(sum(o["financial_exposures"] for o in observations),
                                                               sum(o["retrieved"] for o in observations))
                         if role not in roles[FINANCE] else None,
                         "authorized_hit_at_5": rate(sum(o["target_hit"] for o in eligible), len(eligible)),
                         "authorized_afe_hit_at_5": rate(sum(o["target_hit"] for o in afe_rows), len(afe_rows)),
                         "authorized_routed_afe_hit_at_5": rate(sum(routed_afe), len(routed_afe)),
                         "authorized_hit_at_5_by_tier": per_tier,
                         "latency": {"filtered": a, "unfiltered": b,
                                     "overhead_ms": {k: round(a[k] - b[k], 4) for k in ("p50_ms", "p95_ms")}},
                         "queries": observations}
    return {"roles": by_role, "target_queries_present": sum(map(bool, targets.values())),
            "tier_by_chunk_count": dict(Counter(pool.tiers.values())), "financial_value_chunks": len(pool.financial),
            "financial_value_chunks_outside_financial_tier": sum(pool.tiers[cid] != FINANCE for cid in pool.financial)}


def bm25_search(pool: Package):
    index = BM25(pool.chunks)

    def search(question, role, allowed, scope=None):
        eligible = allowed if scope is None else (scope if allowed is None else scope & allowed)
        return [cid for cid, _ in index.search(question, k=K, allowed=eligible)]

    return search


def downstream_probes(registered: dict) -> list[dict]:
    result = list(registered["downstream"])
    questions, facts = load_questions("prototype")
    by_id = {row["id"]: row for row in questions}
    for ident in registered["baseline_questions"]["prototype"]:
        row = by_id[ident]
        result.append({"id": ident, "set": "prototype", "question": row["question"],
                       "legacy": sorted({cid for fact in row["gold"] for cid in facts[fact]["chunks"]})})
    daily = read_json(ROOT / "graphrag/gold/ak3_daily_v0.json")
    by_id = {row["id"]: row for row in daily["questions"]}
    facts = {row["id"]: row for row in daily["facts"]}
    for ident in registered["baseline_questions"]["ak3_daily"]:
        row = by_id[ident]
        result.append({"id": ident, "set": "ak3_daily", "question": row["question"],
                       "facts": [facts[fact] for fact in row["gold"]]})
    return result


def probe_targets(probe: dict, package: Package, legacy: dict) -> set[str]:
    from graphrag.validate import written_in

    if "legacy" in probe:
        return {legacy[cid] for cid in probe["legacy"] if legacy.get(cid) in package.records}
    if "facts" in probe:
        return {cid for cid, row in package.records.items() for fact in probe["facts"]
                if written_in(fact["value"], row["text"]) and any(
                    f"-appx-{source['appx']}-" in row["doc_id"] and source["page"] in row["pages"]
                    for source in fact["sources"])}
    return {cid for cid, row in package.records.items() if anchor_matches(probe, row)}


def downstream_cpu(package: Package, probes: list[dict]) -> dict:
    from graphrag.factgraph import to_graph
    from graphrag.ontology import load as load_k2
    from graphrag.tables import extract
    from graphrag.validate import validate

    index = BM25(package.chunks)
    legacy = {r["old_chunk_id"]: r["new_chunk_id"] for r in read_json(package.path / "legacy_chunk_ids.json")}
    candidates = extract(package.chunks, load_k2(), package.path / "tables.jsonl")
    facts, rejected = validate(candidates, {c.id: c.text for c in package.chunks}, strict=True)
    graph = to_graph(facts)
    citing_facts = Counter(fact["chunk"] for fact in facts)
    observations = []
    for probe in probes:
        targets = probe_targets(probe, package, legacy)
        retrieved = {cid for cid, _ in index.search(probe["question"], k=K)}
        routed = retrieved
        if "type" in probe:
            scope = {cid for cid, row in package.records.items()
                     if re.search(probe["doc"], row["doc_id"]) and probe["type"] == row["type"]}
            routed = {cid for cid, _ in index.search(probe["question"], k=K, allowed=scope)}
        observations.append({"id": probe["id"], "set": probe["set"], "targets": len(targets),
                             "hit_at_5": bool(retrieved & targets), "routed_hit_at_5": bool(routed & targets),
                             "relevant_retrieved": len(retrieved & targets),
                             "routed_relevant_retrieved": len(routed & targets),
                             "target_chunks_with_k2_facts": sum(cid in citing_facts for cid in targets)})
    return {"recall_at_5": rate(sum(r["hit_at_5"] for r in observations), len(observations)),
            "routed_recall_at_5": rate(sum(r["routed_hit_at_5"] for r in observations), len(observations)),
            "relevant_chunk_recall_at_5": rate(sum(r["relevant_retrieved"] for r in observations),
                                              sum(r["targets"] for r in observations)),
            "recall_by_set": {key: rate(sum(r["hit_at_5"] for r in observations if r["set"] == key),
                                        sum(r["set"] == key for r in observations))
                              for key in sorted({p["set"] for p in probes})},
            "facts_extracted": len(candidates), "facts_kept": len(facts), "facts_rejected": rejected,
            "fact_nodes": len(graph["nodes"]), "fact_edges": len(graph["relationships"]), "probes": observations}


def save_reports(reports: dict, provenance: dict) -> None:
    inputs = {}
    for name, report in reports.items():
        path = OUT / f"{name}.json"
        atomic_json(path, report)
        inputs[path.relative_to(ROOT).as_posix()] = digest(path)
    atomic_json(SNAPSHOT, {"schema_version": "track_a_cross_track/1", "inputs_sha256": inputs,
                           "provenance_sha256": provenance, **reports})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-docker", action="store_true", help="run the CPU and file benchmarks without stores")
    parser.add_argument("--repeats", type=int, default=7, help="timed repeats per query and role")
    parser.add_argument("--readers", type=int, choices=range(16, 33), default=16, metavar="16–32")
    parser.add_argument("--per-doc-timeout", type=float, default=180)
    args = parser.parse_args(argv)
    if args.repeats < 1 or not math.isfinite(args.per_doc_timeout) or args.per_doc_timeout <= 0:
        parser.error("positive repeats and per-document timeout are required")
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    OUT.mkdir(parents=True, exist_ok=True)
    rules = {entry["tier"]: set(entry["allowed_roles"]) for entry in read_json(POLICY)["tiers"]}
    registered = read_json(QUERIES)
    queries = registered["rbac"]
    probes = downstream_probes(registered)
    if Counter(q["tier"] for q in queries) != dict.fromkeys(rules, 15) or len(probes) != 20:
        raise ValueError("registered query counts differ from the benchmark design")
    packages = {name: load_package(*paths, rules) for name, paths in PACKAGES.items()}
    pools = {name: pool_packages(packages[name], packages["local-non-demo-v3"]) for name in (BASELINE, CANDIDATE)}
    guarded_pools = {name: guard_financial_values(pool) for name, pool in pools.items()}
    skipped = {"status": "NOT EVALUATED", "reason": "--skip-docker"}
    rbac = {"status": "VERIFIED", "queries": len(queries), "repeats": args.repeats, "k": K,
            "bm25": {name: score_rbac(pool, queries, rules, bm25_search(pool), args.repeats)
                     for name, pool in pools.items()},
            "guarded_bm25": {name: score_rbac(pool, queries, rules, bm25_search(pool), args.repeats)
                             for name, pool in guarded_pools.items()},
            "postgresql": skipped}
    downstream = {"status": "VERIFIED", "k": K, "llm_calls": 0,
                  "cpu": {name: downstream_cpu(packages[name], probes) for name in (BASELINE, CANDIDATE)}, "stores": skipped}
    downstream["recall_delta_percentage_points"] = round(
        downstream["cpu"][CANDIDATE]["recall_at_5"]["percent"] - downstream["cpu"][BASELINE]["recall_at_5"]["percent"], 2)
    downstream["routed_recall_delta_percentage_points"] = round(
        downstream["cpu"][CANDIDATE]["routed_recall_at_5"]["percent"]
        - downstream["cpu"][BASELINE]["routed_recall_at_5"]["percent"], 2)
    citations = cross_track_citation_audit.run(packages[BASELINE].path)
    print("CPU retrieval and recorded citation audit complete", flush=True)
    operations = {"fault_isolation": cross_track_fault_benchmark.run(OUT, args.per_doc_timeout), "concurrent_publish": skipped}
    reports = {"rbac": rbac, "downstream": downstream, "citation_audit": citations, "operations": operations}
    provenance = {path.relative_to(ROOT).as_posix(): digest(path) for path in (QUERIES, POLICY)}
    for release, sidecars in PACKAGES.values():
        for path in (release / "SHA256SUMS", sidecars / "sidecars-manifest.json"):
            provenance[path.relative_to(ROOT).as_posix()] = digest(path)
    if not args.skip_docker:
        try:
            from scripts.cross_track_store_benchmark import run

            rbac["postgresql"], downstream["stores"], operations["concurrent_publish"] = run(
                OUT, packages, pools, queries, rules, args.repeats, args.readers)
        except Exception as error:
            failed = {"status": "NOT EVALUATED", "reason": f"store benchmark did not finish ({type(error).__name__})"}
            rbac["postgresql"] = downstream["stores"] = operations["concurrent_publish"] = failed
            save_reports(reports, provenance)
            print(f"Store benchmark failed: {error}", file=sys.stderr)
            return 2
    save_reports(reports, provenance)
    print(f"Wrote cross-track reports under {OUT.relative_to(ROOT)}", flush=True)
    raw_runs = list(rbac["bm25"].values())
    guarded_runs = list(rbac["guarded_bm25"].values())
    if not args.skip_docker:
        raw_runs.extend(rbac["postgresql"]["pools"].values())
        guarded_runs.extend(rbac["postgresql"]["guarded_pools"].values())
    zero_leakage = (all(role["unauthorized_chunk_rate"]["numerator"] == 0
                        for pool in raw_runs + guarded_runs for role in pool["roles"].values())
                    and all((role["financial_value_exposure_rate"] or {"numerator": 0})["numerator"] == 0
                            for pool in guarded_runs for role in pool["roles"].values()))
    return int(not (zero_leakage and operations["fault_isolation"]["pass"] and
                   (args.skip_docker or (downstream["stores"]["pass"] and operations["concurrent_publish"]["pass"]))))


if __name__ == "__main__":
    raise SystemExit(main())
