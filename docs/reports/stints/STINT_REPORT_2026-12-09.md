# Stint report: 25 November to 9 December 2026

**Status: draft.** Covers the work following the 25 November advisor meeting.<br>
**For:** Dr. Le Duy Dung and MSc. Nguyen Anh Tuan · **From:** Thai Huu Tri, Nguyen Le Hung, Tran Quang Khai<br>
**Follows:** the [25 November meeting](../../requirements/supervisor-meeting-2026-11-25.md) and the [previous stint report](STINT_REPORT_2026-11-27.md)

## 1. In short

- On 25 November, Dr. Le Duy Dung asked the team to slow down on new features and make **evaluation**, **access by role (security by design)**, **written acceptance criteria**, **tool selection rationale**, and a **plug-and-play comparison platform** first-class parts of the system ([decisions D-70 to D-73](../../PROJECT_DESIGN.md#131-decision-register)).
- **Shared stores are now live over a private Tailscale network**, running Track A's upgraded **`demo-v3`** package (1,470 passages with search vectors, 161 daily activities, 206 checked facts, 302 pages). Teammates' Windows machines connect directly to Hung's Mac and verify 100% chunk parity, 58/58 event query replays, and FastAPI read-path routes.
- **Track A delivered blind human-verified evaluation evidence**: 42 cases checked blind against source PDF renders, a progressive ablation (`C0→C4` plus `demo-v3`: **401/401** exact numeric cells and **0/101** multipage activity rows dropped), a clean-room `pypdfium2` zero-AGPL audit, cross-reader judge calibration (Cohen's κ and Rogan–Gladen adjustment), a 100,000-PDF scale reliability model, an offline NDA onboarding guard, and a record-level access-control sidecar RFC.
- **Track B delivered machine-checked gates, statistical rigor, calibrated judging, and pre-ranking RBAC**: **10/10** Track B acceptance gates met (`graphrag.bench gate`), `B0→B5` progressive ablation with 95% Wilson intervals and paired McNemar tests, a separation of **selective accuracy (96.6%, 86/89)** from **silent wrong-value risk (2.52%, 3/119)** on `E33`, a structured LLM-as-a-Judge harness with anti-circularity checks, plug-and-play research variants, a consolidated selection rationale, and fail-closed role filtering across the engine and FastAPI routes (**0 leaked records**).
- **What is still open:** loading Track A's access labels into PostgreSQL and Neo4j (Track C `R1`), Track C's acceptance gates (`R6`), one cross-track CI integration test (`R7`), a 24/7 server for external experts, VPI domain expert names, and a GPU to run the expert question set and judge calibration.

## 2. Response to the 25 November meeting

| Asked on 25 November | Decision | Current state | Where recorded |
|---|---|---|---|
| Evaluation as a major component (hybrid human gold + calibrated judge, replicable method) | D-70 | **Track A done** (42 human-verified cases + judge calibration + 100k-PDF model). **Track B harness & stats done** (`eval_stats.py`, `judge.py`); awaits VPI expert grading for live judge calibration | [Evaluation & Trust Spec](../../EVALUATION_AND_TRUST_SPEC.md), [Track A evidence](../../tracks/A-ingestion/EXTRACTION_AND_EVALUATION_EVIDENCE.md) |
| Access by role built in from the start (security by design) | D-71 | **Track A sidecar RFC built**; **Track B engine & FastAPI routes enforce `X-User-Role` before ranking (0 leaks)**; **Track C store persistence pending (`R1`)** | [RBAC RFC](../../tracks/A-ingestion/RFC-K1-v1.1-RBAC-and-Provenance.md), [PROJECT_DESIGN.md §10.3](../../PROJECT_DESIGN.md#103-access-by-role-security-by-design-d-71) |
| Written acceptance criteria & SE discipline (unit + integration tests) | D-72 | **Track A & Track B machine-checked gate files and tests done** (Track B: 10/10 met; 328+ engine, 114 backend tests). **Track C gates (`R6`) & full A→C→B CI test (`R7`) pending** | [Track A gates](../../tracks/A-ingestion/ACCEPTANCE_CRITERIA.md), [Track B gates](../../tracks/B-graphrag/ACCEPTANCE_CRITERIA.md) |
| Explicit tool/model selection rationale & licensing ("why X not Y?", English-first) | D-72 | **Track A & Track B selection records and zero-AGPL audits done**; English-first drilling scope documented | [Track A rationale](../../tracks/A-ingestion/SELECTION_RATIONALE_AND_LICENSES.md), [Track B rationale](../../tracks/B-graphrag/SELECTION_RATIONALE.md) |
| Plug-and-play comparison platform for anh Tuấn's research | D-73 | **Built**: `graphrag.bench` swaps model profiles and pipeline variants (`configs/graphrag/variants/`) with paired McNemar's test and 95% CIs | [Research Benchmarking Guide](../../RESEARCH_BENCHMARKING_GUIDE.md) |
| Real VPI experts and optional NDA documents | Q2, Q16 | **Offline NDA guard & SOP built** (Track A); **expert-input path built** (Track B). Waiting on expert names and VPI role rules from anh Tuấn | [VPI NDA Onboarding](../../tracks/A-ingestion/VPI_NDA_ONBOARDING.md), [EXPERT_PILOT.md](../../EXPERT_PILOT.md) |

## 3. System architecture and live shared setup

![The four parts of the system and who owns each](figures/architecture.svg)

**Figure 1. The four parts of the system and who owns each.** Every stage connects through versioned contracts (`K1` packages and sidecars, PostgreSQL and Neo4j stores, unified lane interface, and OpenAPI HTTP routes).

![Current live shared store setup over Tailscale](figures/tailscale-topology.svg)

**Figure 2. Current live shared store architecture (`C-F12`, `C-D09`, `B-F88`).** Hung's Mac (M2, 16 GB) hosts PostgreSQL with pgvector and Neo4j on request over a private Tailscale mesh, serving Track A's upgraded `demo-v3` package (1,470 passages, 161 events, 206 facts). Both Khai's and Tri's Windows machines verified 100% chunk parity (`1,470/1,470`), 58/58 event plan replays, and FastAPI read routes live over the tailnet. A dedicated cloud server is still required for 24/7 external access by VPI experts.

![How the application runs: containers behind one password](figures/deployment.svg)

**Figure 3. Containerized deployment layout.** For a permanent demo server, Docker Compose starts the reverse proxy, FastAPI backend, answering engine, PostgreSQL, Neo4j, nightly backup, and group-chat monitor with one command.

## 4. Question answering, knowledge graph, and security by design

![How a question is answered, step by step](figures/question-flow.svg)

**Figure 4. Path of a question through the coordinator.** Open-weight models (≤ 8B parameters, never commercial APIs) are called at most twice: once to frame the question and once to write the answer from verified evidence. Totals over time are calculated in Python, and every citation and numeric value is checked against the source text in code.

![The knowledge graph: one graph, two regions, joined at the well](figures/knowledge-graph.svg)

**Figure 5. One knowledge graph with two regions.** Daily activities (161 events across 27 days for AK-3) are parsed without an AI model; well facts (206 checked facts across 5 wells) combine table rules and checked model extraction. Every node cites its source passage so any answer traces back to a rendered PDF page. Inferred causes are never stored in the graph.

![Security by design: role-based access enforced before ranking and context assembly](figures/rbac-flow.svg)

**Figure 6. Security by design (`D-71`).** Track A's `security_metadata.jsonl` sidecar classifies every file, page, table, form, and chunk into three tiers (`technical_standard`, `operational_internal`, `confidential_financial`), bound by a SHA-256 manifest. The consumer verifies the manifest fail-closed (any mismatch denies all records) and filters chunks, facts, and events **before** BM25, vector search, graph expansion, or LLM prompt assembly. FastAPI enforces `X-User-Role` across all read routes (returning 404 on restricted chunks/pages) and restricts `/v1/admin/*` routes to authorized roles (403 otherwise). Live verification on `demo-v3` and `bench gate` (`b10-rbac-zero-leakage`) recorded **0 leaked records**.

## 5. Evaluation as a major component and trust at scale

![Evaluation as a first-class component: three-tier hybrid methodology](figures/eval-architecture.svg)

**Figure 7. Three-tier hybrid evaluation architecture (`D-70`, `D-72`, `D-73`).** Deterministic code handles exact scoring (numbers, dates, event totals, citations, RBAC zero-leakage) at zero cost. A small human/expert golden set anchors quality. A structured LLM-as-a-Judge (`graphrag/judge.py`) scales evaluation for free-text and causal answers, calibrated against the human set via Cohen's κ, sensitivity, specificity, and Rogan–Gladen bias adjustment with 95% bootstrap confidence intervals and an automatic `same_model_bias_warning` guard.

### Track A extraction evidence (`demo-v2` vs `demo-v3`)

![Track A progressive ablation on 42 blind human-verified cases](figures/track-a-ablation.svg)

**Figure 8. Track A progressive ablation on blind human-verified demo gold.** Holding the Docling Fast conversion cache fixed, upright casing recovery, multipage joining, domain repairs, and `demo-v3`'s upright activity and financial summary recovery lift exact numeric cells from **178/401 (44.4%)** to **401/401 (100.0%)**, AFE keyed cells from **0/12** to **12/12**, and multipage activity row drops from **54/101** down to **0/101**.

- **Out-of-demo blind holdout (8 unseen PDFs, 253 pages):** 3 pass, 2 partial, 3 fail (58 rows dropped across 4 silent cases) — showing honestly where generalisation beyond one report family still needs work.
- **100,000-PDF scale reliability model (2,000,000 pages):** Combining cross-reader checks with a visual judge cascade models a **94.7% reduction in human review hours** (25,000 h → 1,324.5 h).
- **Zero-AGPL clean-room audit:** Exporting with `pypdfium2` alone (blocking `fitz`/`pymupdf`) preserved **280/401** numeric cells and **206/206** form pairs (losing 1 of 14 table joins).

### Track B answering evidence and selective accuracy

![Track B progressive ablation and E33 trust breakdown](figures/track-b-ablation.svg)

**Figure 9. Track B progressive ablation (`B0→B5`) with 95% Wilson intervals and `E33` trust breakdown.** Moving from plain BM25 on a 4B model (`B0`: 21/31, 67.7%) to code checks, Qwen3-8B, well routing, validated fact sheets, event graphs, and the 4-lane coordinator (`B5`: 102/119, 85.7%; rescored 101/119 under exact integer matching) lifts accuracy while keeping average calls at **1.54/question**.

Crucially for enterprise trust, separating **safe abstention** from **silent wrong answers** on `E33` shows:

| Trust metric (`E33`, 119 team-written questions) | Measured | 95% Wilson CI | Meaning for decision-makers |
|---|---:|---|---|
| Overall accuracy | 102/119 (85.7%) *(101/119 exact int)* | `[78.3%, 90.9%]` | End-to-end usefulness across all 4 lanes |
| **Selective accuracy** (when answering, not abstaining) | **86/89 (96.6%)** | `[90.5%, 98.8%]` | Reliability whenever the system gives an answer |
| **Silent wrong-value rate** (hallucinated/wrong number) | **3/119 (2.52%)** | `[0.86%, 7.15%]` | Safety risk (projected ~25 per 1,000 queries) |
| Citation support rate (answered rows) | **89/89 (100.0%)** | `[95.9%, 100.0%]` | Every answer points to verified source text |
| Track B machine-checked gates (`bench gate`) | **10/10 MET** | — | Includes live `b10-rbac-zero-leakage` (0 leaks) |

*Caveat:* All Track B question sets so far were written by the team and are never reported as domain-expert validation.

![From an expert's input to a test](figures/expert-path.svg)

**Figure 10. Path from a domain expert's input to a frozen evaluation set.** Marks made in the application or in a plain spreadsheet compile into a frozen question file with one command, ready for the first VPI drilling engineers.

## 6. What each person built in this stint

### Khai: ingestion evaluation, `demo-v3`, security sidecars, and NDA readiness

- **Human-verified gold & progressive ablation (`A-F47`–`A-F52`):** 42 blind human-verified cases against rendered PDF pages, `C0→C4` ablation, `demo-v3` candidate (401/401 exact numeric cells, 0/101 activity rows dropped), and 8-PDF blind local holdout.
- **Judge calibration & 100k-PDF projection:** Cross-reader and QA-sidecar calibration (Cohen's κ, Rogan–Gladen adjusted defect rate with bootstrap CI), 100k-PDF capacity/cost model, and GPU VLM judge runner (`scripts/run_gpu_server_benchmarks.py`).
- **Acceptance gates, selection rationale & zero-AGPL audit:** Proposed Track A gate file and tests, consolidated tool selection rationale with automated citation checker, and clean-room `pypdfium2` export verification.
- **Security & NDA onboarding:** Record-level `security_metadata.jsonl` sidecar with SHA-256 manifest, `RFC-K1-v1.1-RBAC-and-Provenance.md`, `--offline` socket/git-ignore guard, and VPI NDA SOP.
- **Cross-track enterprise benchmarks (`A-F53`):** RBAC zero-leakage, Postgres/Neo4j store parity, citation faithfulness, and zero-downtime ops benchmark scripts.

### Hung: live shared stores on Tailscale and `demo-v3` adoption

- **Interim shared hosting (`C-D08`, `C-F12`):** Configured Hung's Mac (M2, 16 GB) to host PostgreSQL with pgvector and Neo4j over Tailscale (tailnet-only TCP ports, random passwords kept outside Git), verified from teammates' Windows machines.
- **Upgraded shared store to `demo-v3` (`C-F13`, `C-D09`):** Validated and loaded Track A's `demo-v3` (1,470 chunks and Metal embeddings in 129 s, 67/67 vector search parity, 161 events, 58/58 plan replays, 206 facts with 0 missing chunks).

### Tri: evaluation platform, acceptance gates, judge harness, RBAC filter, and spec/plan sync

- **Statistical rigor & ablation (`graphrag/eval_stats.py`, `bench report`, `bench compare --stats`):** 95% Wilson and bootstrap CIs, paired McNemar's test, automated error taxonomy, `B0→B5` ablation, and dual scale projection (overall misses vs. silent wrong-value risk).
- **Acceptance gates & selection rationale:** 10 machine-checked Track B gates (`configs/benchmarks/track_b_gates_v1.json`, `bench gate`), consolidated Track B selection rationale and zero-AGPL runtime audit, and the [Evaluation, Trust at Scale & Explainability Specification](../../EVALUATION_AND_TRUST_SPEC.md) (including a 10-question defense Q&A).
- **Calibrated LLM-as-a-Judge & plug-and-play bench (`graphrag/judge.py`, `configs/graphrag/variants/`):** Structured rubric judge with checkpointing, Cohen's κ, Rogan–Gladen adjustment, anti-circularity guard, variant configs, and [Research Benchmarking Guide](../../RESEARCH_BENCHMARKING_GUIDE.md).
- **Engine fixes (`B-F87`):** Guarded invented non-productive codes on general NPT cause questions, accepted purpose clauses (`to stop/prevent/...`) as stated causes, added context size and thinking settings to bench resume identity, and fixed empty-corpus BM25 division-by-zero.
- **Documentation & architecture sync:** Added the 25 November meeting digest, updated `PROJECT_DESIGN.md` to v4.0 (`D-70`–`D-73`, `Q16`), restructured `DEVELOPMENT_PLAN.md` to v3.5, and adopted `demo-v3` (`B-D52`, `B-F88`).

### Tri and Hung together: backend RBAC enforcement and live store verification

- **End-to-end consumer RBAC (`graphrag/rbac.py`, `backend/app.py`, `backend/service.py`):** Fail-closed sidecar verification, pre-ranking filtering in `Engine.for_role()`, `X-User-Role` enforcement on all read and admin HTTP routes, live `b10-rbac-zero-leakage` gate, and live Tailscale verification against Hung's `demo-v3` stores (`B-F88`).

## 7. Weak points and honest limits

1. **No domain-expert evaluation yet:** Every Track B question set is team-written (`B-D22`). Confidence intervals on 10–31 question probes remain wide until $N \ge 50$–$100$ expert-reviewed questions are collected.
2. **Generalisation beyond one report family:** Track A's 8-PDF blind holdout had 3 passes, 2 partials, and 3 failures; Track B's daily and event lanes are still measured on AK-3 alone.
3. **RBAC not yet persisted in PostgreSQL/Neo4j:** Track A emits the sidecar and Track B/FastAPI enforce it in memory, but Track C has not yet loaded `security_metadata.jsonl` into PostgreSQL and Neo4j (`R1`).
4. **LLM reruns on `demo-v3` pending:** `demo-v3` passed all deterministic store, event-plan, FastAPI, and RBAC checks, but `E32` and `E34` have not yet been rerun with Qwen3-8B on `demo-v3`.
5. **No 24/7 server or GPU yet:** Hung's Mac hosts the stores on request over Tailscale, which cannot serve external VPI experts at any hour.
6. **Housekeeping items:** `platform/validate_k1.py` still checks K1 v0 only; Track A's `demo-v3` manifest still lists `pymupdf` (to confirm check-only vs. runtime, `C-F13`); four historical Track A benchmark manifests (`E35`/`E38`/`E40`) remain uncommitted.

## 8. What the team needs next

| Priority | Item | Owner | Unblocks |
|---|---|---|---|
| 1 | Approve the [resource request](../RESOURCE_REQUEST_2026-11-24.md) (5 million VND / ~US$190 for 3 months) | Anh Trường / Advisors | 24/7 cloud server for VPI experts + rented GPU for expert runs & judge calibration |
| 2 | Name 1–2 VPI drilling engineers and confirm VPI's role/tier access rules (`Q2`, `Q16`) | MSc. Nguyen Anh Tuan | First real expert question set, reasoning review, and production RBAC policy |
| 3 | Persist `security_metadata.jsonl` in PG/Neo4j (`R1`), add Track C gates (`R6`), and join the A→C→B CI test (`R7`) | Hung (with Tri & Khai) | Full database-backed RBAC and complete cross-track acceptance gates |
| 4 | Accept/finalize Track A gates, confirm `pymupdf` manifest note, and resolve the 4 older manifest links (`R8`) | Khai | Clean Track A release acceptance |
| 5 | Optional: expose `Qwen3-8B` on Hung's Mac over Tailscale (port `8080`) | Hung & Tri | Fast (~5 min) `E32`/`E34` rerun on `demo-v3` before rented GPU arrives |
