# Track B acceptance criteria (answering engine)

Status: **PROPOSED, 9 December 2026.** Machine thresholds: [`configs/benchmarks/track_b_gates_v1.json`](../../../configs/benchmarks/track_b_gates_v1.json) (format `track_b_gates/1`, read by `python -m graphrag.bench gate`). `tests/test_track_b_acceptance_gates.py` checks that every gate ID below exists in the JSON and vice versa.

## 1. What a gate result means

A gate status is one of `MET (measured)`, `NOT MET (measured)`, or `NOT MEASURED`. A status is written only from a measured run file in `graphrag/results/` or a verified test suite. All runs below use team-written question sets; an expert-reviewed set (D-64) is required before claiming external validation.

## 2. Gates

| Gate | Metric | Threshold | Kind | Measured on |
|---|---|---|---|---|
| `b1-prototype-baseline` | `accuracy` | `>= 0.80` | blocking | `E17_answers_bm25_k5_qwen3-8b.json` |
| `b2-stores-e2e-parity` | `accuracy` | `>= 0.80` | blocking | `E32_stores_prototype.json` |
| `b3-coordinator-pool` | `accuracy` | `>= 0.80` | blocking | `E33_cpu_coordinator_pool.json` |
| `b4-events-heldout` | `accuracy` | `>= 0.80` | blocking | `E28_heldout_graph.json` |
| `b5-citation-support` | `citations_supported_rate` | `>= 0.95` | blocking | `E33_cpu_coordinator_pool.json` |
| `b6-no-wrong-values-rate` | `no_wrong_values_rate` | `>= 0.90` | advisory | `E33_cpu_coordinator_pool.json` |
| `b7-reasoning-problem-found` | `reasoning.problem_found_rate` | `>= 0.70` | advisory | `E34_reasoning_probe_v1_cpu.json` |
| `b8-reasoning-unsupported-max` | `reasoning.unsupported_claims` | `<= 4` | advisory | `E34_reasoning_probe_v1_cpu.json` |
| `b9-calls-per-question-max` | `calls_per_q` | `<= 2.5` | blocking | `E33_cpu_coordinator_pool.json` |
| `b10-rbac-zero-leakage` | `rbac.leaked_records` | `== 0` | blocking | `tests/test_graphrag_rbac.py` |
