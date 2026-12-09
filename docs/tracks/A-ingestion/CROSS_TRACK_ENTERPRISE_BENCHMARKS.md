# Cross-track enterprise benchmarks

Run the suite from the repository root with `PYTHONPATH=src` and `PYTHONDONTWRITEBYTECODE=1`. Start the local PostgreSQL and Neo4j services with `docker compose -f platform/docker-compose.yml up -d --wait postgres neo4j`. Use the ingestion environment's Python to run `scripts/run_cross_track_benchmarks.py`. `--skip-docker` runs the CPU, recorded-evidence and fault-isolation checks. Stop both services with `docker compose -f platform/docker-compose.yml stop --timeout 90 postgres neo4j` after the run. The [evidence snapshot](../../../configs/benchmarks/track_a_cross_track_summary_v1.json) records the metrics, report digests, and release and policy inputs. [src: scripts/run_cross_track_benchmarks.py; platform/docker-compose.yml]

## A. RBAC and retrieval latency

**VERIFIED.** The paired retrieval pools hold the same local non-demo candidate alongside each demo profile. Track A's release-bound security metadata defines the role allowlist. BM25 applies that allowlist before returning hits. PostgreSQL applies the role access table in a CTE over session-local Track C tables. The unfiltered latency comparison uses the same candidate pool and query order. [src: configs/benchmarks/track_a_cross_track_summary_v1.json; configs/corpus/access_control.json; scripts/cross_track_store_benchmark.py]

The financial value check examines printed currency and AFE patterns independently of the stored tier. The guarded replay promotes chunks detected by that check to `confidential_financial` in the benchmark's in-memory and temporary SQL policies. It tests the same query set and financial detector. Production policy enforcement and detector recall on unseen documents are **NOT EVALUATED**. [src: configs/benchmarks/track_a_cross_track_summary_v1.json; scripts/run_cross_track_benchmarks.py]

The suite ran 45 registered queries with 7 timing repeats per role and mode. In the candidate pool the original sidecars allowed printed financial content through to both unprivileged roles, even though each backend returned zero chunks forbidden by those sidecars. Verification of zero financial exposure applies to the guarded replay. [src: configs/benchmarks/track_a_cross_track_summary_v1.json; configs/benchmarks/track_a_rbac_queries_v1.json]

| Candidate pool engine and role | Sidecar-forbidden hits | Financial exposure, original | Financial exposure, guarded | Authorized hit rate at five, original | Original filter overhead p50 / p95, ms | Source |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| BM25 · drilling engineer | 0/225 | 7/225 (3.11%) | 0/225 | 2/30 | 0.8401 / 0.7907 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| BM25 · executive | 0/225 | — | — | 2/45 | 0.8404 / 1.0062 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| BM25 · finance controller | 0/225 | — | — | 2/15 | 0.0934 / 0.276 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| BM25 · operations manager | 0/225 | — | — | 2/45 | 0.3449 / 1.1783 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| BM25 · well-site geologist | 0/225 | 7/225 (3.11%) | 0/225 | 2/30 | 0.4377 / 0.8513 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| PostgreSQL · drilling engineer | 0/225 | 6/225 (2.67%) | 0/225 | 4/30 | 13.4431 / 15.6477 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| PostgreSQL · executive | 0/225 | — | — | 8/45 | 14.0328 / 15.8743 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| PostgreSQL · finance controller | 0/225 | — | — | 4/15 | −3.9654 / −4.4349 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| PostgreSQL · operations manager | 0/225 | — | — | 8/45 | 13.8774 / 15.0847 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| PostgreSQL · well-site geologist | 0/225 | 6/225 (2.67%) | 0/225 | 4/30 | 13.8801 / 15.1338 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |

For the privileged roles, broad AFE retrieval scored 0/9 for each role, engine and demo profile. When the queries were routed to tables in their named report, PostgreSQL improved from 0/9 to 9/9 for finance controllers and from 0/9 to 4/9 for executives and operations managers. Routed BM25 remained at 0/9. [src: configs/benchmarks/track_a_cross_track_summary_v1.json]

## B. Retrieval, store parity and graphs

**VERIFIED.** The Track C workflow loads each demo profile through the real stores. PostgreSQL compares chunk records in package order and rebuilds pages from the stored chunks. Neo4j checks the loaded event and mapped fact regions. The benchmark restores the canonical demo package and graph through the same loader. [src: configs/benchmarks/track_a_cross_track_summary_v1.json; platform/run_release.py; platform/k1_store.py]

| Store check | Demo baseline | Demo candidate | Source |
| --- | ---: | ---: | --- |
| PostgreSQL chunks identical | 1,474/1,474 | 1,470/1,470 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| PostgreSQL pages rebuilt | 302/302 (100.0%) | 302/302 (100.0%) | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| Neo4j events verified | 161 | 161 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| Neo4j non-productive events | 28 | 28 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| Neo4j event-to-source edges | 509 | 509 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| Neo4j mapped facts verified | 206 | 206 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| K1 validation, seconds | 2.06 | 1.92 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| PostgreSQL load and checks, seconds | 0.76 | 0.65 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| Event build, seconds | 0.28 | 0.3 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| Neo4j event load and checks, seconds | 0.19 | 0.18 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| Mapped fact build, seconds | 1.8 | 1.82 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| Neo4j fact load and checks, seconds | 0.2 | 0.22 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |

The retrieval probe uses passage anchors for AFE and Activity Detail, legacy gold mappings for the prototype, and source pages and gold values for daily reports. A query counts as a hit when the retrieved chunks include at least one of its registered evidence chunks. The table-routed replay limits the AFE and Activity Detail questions to tables in their named reports. The table-fact probe runs Track B's existing K2 mappings and strict validation. [src: configs/benchmarks/track_a_cross_track_summary_v1.json; configs/benchmarks/track_a_rbac_queries_v1.json; scripts/run_cross_track_benchmarks.py]

| Retrieval measure | Demo baseline | Demo candidate | Source |
| --- | ---: | ---: | --- |
| Questions with evidence in the top five | 5/20 | 5/20 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| Questions with evidence in the top five, table-routed replay | 7/20 | 7/20 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| Relevant chunks retrieved in the top five | 15/75 | 5/48 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| Strict table facts kept | 157 | 157 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |

Question-level recall gained 0 percentage points. The candidate recovered the AFE table, but BM25 did not rank its registered evidence in the top five in either run. The activity rows consolidated into fewer chunks, changing the denominator of the chunk-level metric. [src: configs/benchmarks/track_a_cross_track_summary_v1.json; configs/benchmarks/track_a_evidence_summary_v1.json]

## C. Recorded citations and model sizing

**VERIFIED.** The audit resolves recorded citation IDs directly, through the legacy map, or through a legacy passage and the matching source PDF page. It checks the source PDF digest and page count and validates spatial boxes against the package's page dimensions. Numeric groundedness checks exact numeric tokens from answered responses against the cited passages and trace-linked evidence. A token match describes evidence occurrence. Row selection, units and inference require separate judgments. [src: configs/benchmarks/track_a_cross_track_summary_v1.json; scripts/cross_track_citation_audit.py]

| Recorded run | Citations resolved | Spatial provenance among resolved K1 v1 citations | Numeric claims grounded | Source |
| --- | ---: | ---: | ---: | --- |
| `E32_stores_prototype` | NOT EVALUATED | NOT EVALUATED | NOT EVALUATED | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| `E32_cpu_k1_prototype` | 22/22 | 22/22 | 24/26 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| `E33_cpu_coordinator_pool` | 1,005/1,021 | 1,004/1,004 | 77/130 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| `E34_reasoning_probe_v1_cpu` | 39/39 | 39/39 | 72/76 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| `E17` Qwen3-8B | 25/25 | 23/23 | 26/28 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| `E17` Qwen3-4B with withholding | 22/22 | 22/22 | 24/25 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| `E17` Qwen2.5-7B | NOT EVALUATED | NOT EVALUATED | NOT EVALUATED | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| `E17` Llama 3.1 8B | 3/3 | 3/3 | 6/6 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| Pooled recorded occurrences | 1,116/1,132 (98.59%) | 1,113/1,113 (100.0%) | 229/291 (78.69%) | `configs/benchmarks/track_a_cross_track_summary_v1.json` |

The E32 store export recorded answer values and lanes, with no citation trace. Its 30 numeric occurrences are outside the groundedness denominator. The Qwen2.5-7B E17 run recorded no citations. [src: configs/benchmarks/track_a_cross_track_summary_v1.json; graphrag/results/E32_stores_prototype.json; graphrag/results/E17_answers_bm25_k5_qwen2.5-7b.json]

**INSPECTED.** The model license classes come from the publisher model cards linked in the evidence snapshot. The accuracy scores come from the recorded E17 runs. [src: configs/benchmarks/track_a_cross_track_summary_v1.json; docs/experiments/E17-model-sweep.md]

| Recorded answer model | Nominal parameters, billions | Correct | License class | Source |
| --- | ---: | ---: | --- | --- |
| Qwen3-4B-Instruct-2507 with withholding | 4 | 22/31 | Apache-2.0 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| Qwen2.5-7B-Instruct | 7 | 8/31 | Apache-2.0 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| Qwen3-8B | 8 | 28/31 | Apache-2.0 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| Llama 3.1 8B Instruct | 8 | 10/31 | Llama 3.1 Community License | `configs/benchmarks/track_a_cross_track_summary_v1.json` |

Qwen3-4B had the highest recorded accuracy among the compared models below the strict `8B` cap. Qwen3-8B had the highest accuracy in the full comparison. [src: configs/benchmarks/track_a_cross_track_summary_v1.json]

## D. Fault isolation and concurrent reads

**VERIFIED.** The fixture sends corrupt and empty files through intake and applies an actual shortened worker deadline to the timeout control. A PDFium text preflight quarantines the deliberately blank fixture. The surviving documents go through the ordinary converter, the K1 exporter, and validation. [src: configs/benchmarks/track_a_cross_track_summary_v1.json; scripts/cross_track_fault_benchmark.py]

The benchmark isolated 4/4 fault cases and exported 2/2 valid documents, including 1 processed after the injected 0.05-second deadline expired. Both exported pages rebuilt and the fixture recorded 0 unhandled exceptions. [src: configs/benchmarks/track_a_cross_track_summary_v1.json]

The publish test commits the release pointer and release rows in one PostgreSQL transaction. Each reader uses a repeatable-read transaction for the pointer and chunks, then checks the ordered package signature and retrieved records against the package selected by that pointer. The benchmark exercises local PostgreSQL and in-process BM25. Production availability, Neo4j cutover latency, and fleet throughput are **NOT EVALUATED**. [src: configs/benchmarks/track_a_cross_track_summary_v1.json; scripts/cross_track_store_benchmark.py]

With 16 readers and 5 publish transactions, 20,881 reads completed at 262.95 queries per second. There were 0 failed reads and 0 partial or dirty reads. The idle baseline uses one reader. [src: configs/benchmarks/track_a_cross_track_summary_v1.json; scripts/cross_track_store_benchmark.py]

| Read latency, ms | Idle | Concurrent publication | Source |
| --- | ---: | ---: | --- |
| Median | 7.4364 | 59.7367 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| 95th percentile | 9.0313 | 84.5301 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
| 99th percentile | 9.6708 | 98.1239 | `configs/benchmarks/track_a_cross_track_summary_v1.json` |
