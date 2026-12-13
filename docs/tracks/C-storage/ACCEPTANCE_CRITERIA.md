# Track C acceptance criteria (the stores)

Status: **ACCEPTED by the Track C owner (Hung), 13 December 2026** (Track C log C-D10). A change to a threshold goes
into a new version of the gate file. Machine thresholds: [`configs/benchmarks/track_c_gates_v1.json`](../../../configs/benchmarks/track_c_gates_v1.json)
(format `track_c_gates/1`), evaluated against the live stores by `platform/gates.py`. `tests/test_platform_gates.py`
checks that this page and the JSON name the same gates.

```bash
python platform/gates.py data/interim/k1/demo-v3 --restore-check --out-json docs/tracks/C-storage/results/R6_gates_demo-v3.json
python platform/scale_test.py demo-v3 --scales 1,10,50 --queries 30 --out docs/tracks/C-storage/results/R6_scale_demo-v3.json
```

## 1. What a status means

A gate is `MET`, `NOT MET` or `NOT MEASURED` (with the reason). It is written only from a number measured on a named
release. Meeting every blocking gate means the stores serve that release as loaded; it does not say the answers are
right (Track B's gates) or the release reads the reports well (Track A's gates).

## 2. Gates

Measured on `demo-v3` (manifest identity `bfc25cac…`, 1,470 chunks), Hung's Mac, PostgreSQL 16.15 with pgvector 0.8.7,
Neo4j 5.26, run `demo-v3-20261213T100152Z`. [Gate report](results/R6_gates_demo-v3.json).

| Gate | What it checks | Threshold | Kind | Measured | Status |
|---|---|---|---|---|---|
| `c1-release-valid` | Track A's validator and the store's own rules (`platform/validate_k1.py`) find no problem in the release | 0 problems | blocking | 0 | MET |
| `c2-store-readback` | Row counts in PostgreSQL equal the manifest, and every page rebuilds from the stored chunks | 0 problems | blocking | 0 (302 / 302 pages) | MET |
| `c3-store-equals-package` | Every stored chunk equals the package's, field by field, in order | 0 differing | blocking | 0 of 1,470 | MET |
| `c4-vectors-complete` | Every chunk has a vector of the embed model | 0 missing | blocking | 0 | MET |
| `c5-vector-search-parity` | A run of this build compared SQL and in-memory top 5 and they agreed (the embed step fails otherwise) | 0 failed | blocking | 0 (67 / 67 searches) | MET |
| `c6-event-chunks-present` | Every chunk an event cites is in PostgreSQL | 0 missing | blocking | 0 | MET |
| `c7-plan-replay` | The recorded event query plans give their recorded results | 0 not replayed | blocking | 0 (58 / 58) | MET |
| `c8-fact-chunks-present` | Every chunk a fact cites is in PostgreSQL | 0 missing | blocking | 0 | MET |
| `c9-labels-cover-store` | Every file, page, parent, table, form and chunk has an access label | 0 without | blocking | 0 | MET |
| `c10-graph-labels` | Every Chunk, Fact, Event and CasingString node has `allowed_roles` | 0 without | blocking | 0 | MET |
| `c11-no-role-leak` | For each of the 5 roles, what the stores return under the role filter equals what Track B's `AccessPolicy` allows | 0 records | blocking | 0 | MET |
| `c12-rerun-same-counts` | Two runs of the same build with the same options give the same counts | 0 differing | advisory | 0 | MET |
| `c13-search-p95-at-scale` | Vector search over the role's chunks, as Track B runs it, at 50 times the demo corpus | p95 ≤ 1,000 ms | advisory | 576 ms | MET |
| `c14-engine-read-at-scale` | Reading a whole release's chunks, as the engine does at start, at 50 times | ≤ 30 s | advisory | 4.45 s | MET |
| `c15-backup-restores` | A `pg_dump -Fc` restored into a scratch database has the same row counts in every K1, label and run table | 0 tables differing | advisory | 0 | MET |

Why these thresholds: the blocking gates are all "nothing lost, nothing extra" checks, so their threshold is zero.
The latency thresholds are well inside an answer's time (a question takes tens of seconds with the model), so the
stores should never be what a user waits for.

## 3. The scale test

`platform/scale_test.py` copies a loaded release, with its vectors and labels, into a separate schema under new file
IDs, measures one query at a time with the role `drilling_engineer`, and drops the schema. The search is exact (no
approximate index). [Report](results/R6_scale_demo-v3.json).

| Scale | Chunks | Role's chunk IDs | Search, role as an ID list (Track B) | Search, role as a join | Search, no filter | Reading every chunk |
|---|---:|---:|---:|---:|---:|---:|
| 1× | 1,470 | 1.6 ms | 7.5 ms | 4.1 ms | 7.6 ms | 0.08 s |
| 10× | 14,700 | 11.6 ms | 89.6 ms | 36.6 ms | 96.6 ms | 0.76 s |
| 50× | 73,500 | 73.3 ms | 576 ms | 165 ms | 597 ms | 4.45 s |

p95 of 30 queries. Search time grows about linearly with the corpus. Passing the role's chunks as an ID list costs
about 3.5 times the join at 50×. Narrowing to one well hardly helps (501 ms), because every copy is the same well.

## 4. Limits

- One machine (Apple M2 laptop, 8 CPUs, PostgreSQL under Docker), one role, synthetic copies of one release: real reports of other wells
  would spread the well filter. Neo4j is not scaled: its regions grow with wells, not text.
- `c5` reads the outcome of the last run that embedded this build, as the `runs` table records it; it needs the
  embedding server to measure again.
- The labels are Track A's, written from the release alone (`pdf_signals: not_evaluated`). The gates check that the
  stores keep them, not that they are right.
- Neo4j is not backed up: it is rebuilt from the release by the runner (`platform/server/backup.sh`).
