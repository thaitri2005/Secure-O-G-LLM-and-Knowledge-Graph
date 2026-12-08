# Track B: tool, model, and architecture selection rationale

Status: Engineering evidence for owner and advisor review, 9 December 2026.

All accuracy numbers below come from team-written or prototype question sets on public GDR drilling reports (AK-3, 56-32, 68-32). An expert-reviewed set (D-64) is required before claiming external validation.

## 1. Selection criteria

1. **Model size cap (D-37):** open-weight models of about 7B parameters or smaller (8B at most) so the entire answering stack fits on a single 16 GB GPU.
2. **Commercial & NDA safety:** zero commercial APIs; zero AGPL dependencies in the deployed runtime.
3. **Structured output reliability:** must honour JSON-schema constrained decoding with near-zero invalid replies.
4. **Measured accuracy & efficiency:** must beat or match plain vector/BM25 RAG at bounded calls, tokens, and latency per question.

## 2. Answer & extraction LLMs (<= 8B)

| Model | Params | Role | AK-3 Prototype (31q) | Notes | Source |
|---|---:|---|---:|---|---|
| **Qwen3-8B (Q4_K_M, thinking off)** | 8B | Answer & Frame | **28/31 (90.3%)** | Selected answer/framing model; beats E10 prototype (23/31) | [E17](../../experiments/E17-model-sweep.md) |
| Qwen3-4B-Instruct-2507 | 4B | Extract | 23/31 (74.2%) | Used for offline extraction (0.85 recall vs 0.51 for 8B) | [E16](../../experiments/E16-neo4j-graphrag-python.md), [E17](../../experiments/E17-model-sweep.md) |
| Llama-3.1-8B-Instruct | 8B | Candidate | 10/31 (32.3%) | Dropped: excessive abstention | [E17](../../experiments/E17-model-sweep.md) |
| Qwen2.5-7B-Instruct | 7B | Candidate | 8/31 (25.8%) | Dropped: excessive abstention | [E17](../../experiments/E17-model-sweep.md) |

## 3. Embeddings & retrieval

| Retriever | AK-3 Hit@5 | 3-Report Hit@5 | Cost / Latency | Decision | Source |
|---|---:|---:|---|---|---|
| **BM25 + Well/Date routing** | **1.00** | **1.00** | ~0 ms index, 0 GPU | **Selected** for single-well & dated daily lookups | [E14](../../experiments/E14-plain-rag-baseline.md), [E18](../../experiments/E18-well-routing.md), [E27](../../experiments/E27-date-filter-and-coverage.md) |
| Qwen3-Embedding-0.6B (dense) | 0.78 | — | Requires embedding server | **Selected** inside per-well fusion for multi-well questions | [E14](../../experiments/E14-plain-rag-baseline.md), [E26](../../experiments/E26-routing-and-strict-facts.md) |
| Unrouted Fusion | 0.87 | 0.91 | Higher index cost | Superseded by well-routed BM25 + per-well fusion | [E15](../../experiments/E15-baseline-checks-in-code.md), [E18](../../experiments/E18-well-routing.md) |

## 4. GraphRAG architecture

| Candidate | Prototype (31q) | Totals over time | Cost per page | Decision | Source |
|---|---:|---:|---:|---|---|
| **4-lane Coordinator + Fact/Event graphs** | **28/31** (30/31 w/ sheet) | **19/23** (held-out) | 0 LLM calls for events | **Selected**: deterministic event totals + code-checked citations | [E22](../../experiments/E22-table-facts.md), [E28](../../experiments/E28-event-graph.md), [E33](../../experiments/E33-coordinator.md) |
| `neo4j-graphrag-python` | 28/31 (no gain) | — | ~4,500 tok/page | Not adopted as base; lessons kept | [E16](../../experiments/E16-neo4j-graphrag-python.md) |
| `LightRAG` (v1.5.7) | 25/31 | — | ~15,000 tok/page | Not adopted: 6x prompt tokens, worse accuracy on 8B | [E19](../../experiments/E19-lightrag.md), [E21](../../experiments/E21-lightrag-k2.md) |

## 5. Language scope rationale (English first)

Drilling and daily operations reports in oil & gas are predominantly authored in English (confirmed by MSc. Nguyen Anh Tuan, 25 November 2026 meeting); Vietnamese–English mixed text occurs mainly in upstream exploration/management summaries. Starting in English aligns with the available public benchmarks and drilling corpus while keeping language tags and multilingual extension paths (`bge-m3` embeddings + `VietOCR`) open for future phases.

## 6. Runtime dependency & license audit (Track B, Backend, Frontend)

| Component | Key packages | Licence | AGPL in runtime? |
|---|---|---|---|
| `graphrag/` | `httpx`, `numpy`, `jsonschema`, `rank-bm25` | BSD-3-Clause / MIT | No |
| `backend/` | `fastapi`, `uvicorn`, `psycopg`, `neo4j`, `pydantic` | MIT / BSD / Apache-2.0 | No |
| `frontend/` | `react`, `vite`, `typescript` | MIT / Apache-2.0 | No |
| Model serving | `llama.cpp` (MIT), `pgvector` (PostgreSQL), `Neo4j Community` (GPLv3 server) | Permissive / GPLv3 server | No |
