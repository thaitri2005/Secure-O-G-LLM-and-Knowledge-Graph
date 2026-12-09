# Evaluation, Trust at Scale, and Explainability Specification

**Date:** 9 December 2026 · **Decisions:** D-70, D-71, D-72, D-73 · **Parent:** [Project specification §12](PROJECT_DESIGN.md#12-quality-and-acceptance)

This document specifies **what** every component of the system evaluates, **how** human gold and calibrated LLM-as-a-Judge combine with scientific rigor, **how** reliability is quantified at enterprise scale (100k documents / 100k queries), **how** every answer is made explainable to a drilling engineer, and **how** the team answers the hardest questions a capstone committee or enterprise buyer will ask.

---

## 1. Evaluation as a First-Class Component (Component Matrix)

Every layer of the system has its own frozen inputs, deterministic checks, statistical bounds, and machine-checked release gates. No component relies solely on end-to-end spot checks.

| Component | What Is Evaluated | Primary Metrics | Ground Truth / Calibration | Machine-Checked Gate |
|---|---|---|---|---|
| **Track A: Ingestion** (`src/graph_builder/`) | Page completeness, native/multipage/rotated tables, RIMBase forms, OCR scans, provenance bboxes, RBAC tier labels | Numeric-exact cell accuracy, row-drop rate, join accuracy, form KV F1, phrase recall, bbox-in-bounds %, cross-reader $\kappa$ | 42 blind human-verified gold cases (`human_gold_decisions_v1.json`) + 364 silver holdout references | `scripts/evaluate_track_a_ingestion.py --gates` ([Track A criteria](tracks/A-ingestion/ACCEPTANCE_CRITERIA.md)) |
| **Track C: Stores** (`platform/`) | Atomic release loading, page rebuild parity, pgvector SQL vs. in-memory top-k parity, Neo4j event/fact graph replay, RBAC persistence | 100% page rebuild, 67/67 vector search parity, 58/58 event plan replay, 0 orphan chunk IDs, p50/p95 query latency under scale | Byte/record parity against K1 release (`k1_store.py compare`) | `platform/run_release.py` 8-step verifier + Track C gates (`R6`, pending) |
| **Track B: Retrieval & Routing** (`graphrag/retrieval.py`, `coordinator.py`) | Well routing, date filtering, multi-well fusion, 4-lane routing accuracy | Hit@5, right-lane rate, fallback rate, prompt tokens/q, calls/q | Frozen gold sets (`prototype`, `ak3_daily`, `ak3_events`, `simulated`) + future VPI expert set | `python -m graphrag.bench gate` ([Track B criteria](tracks/B-graphrag/ACCEPTANCE_CRITERIA.md)) |
| **Track B: Answering & Reasoning** (`graphrag/lanes.py`, `events.py`, `reasoning.py`) | Exact factual accuracy, **selective accuracy** (when answering), **silent wrong-value rate**, citation support, causal stated-cause recall & unsupported claims | Overall accuracy (95% Wilson CI), selective accuracy, silent wrong-value rate, citation resolution %, unsupported-claim count | Code-first deterministic scoring (`scoring.py`, `citations.py`) + calibrated LLM-as-a-Judge (`judge.py`) for free text / causes | `b1`–`b9` in `configs/benchmarks/track_b_gates_v1.json` |
| **Security & RBAC** (`graphrag/rbac.py`, `backend/app.py`) | Fail-closed sidecar verification, pre-ranking chunk/fact/event filtering, HTTP route enforcement (`X-User-Role`, admin 403) | **Leaked records count (must be 0)** across chunks, facts, events, pages, and prompt context | Adversarial multi-role probes (`drilling_engineer` vs. `finance_controller` vs. `executive` vs. unknown vs. tampered sidecar) | `b10-rbac-zero-leakage` executed live inside `bench gate` (`rbac.run_zero_leakage_check()`) |

---

## 2. Hybrid Evaluation Methodology (Human Gold + Calibrated LLM-as-a-Judge)

To balance **scientific rigor** against **annotation cost** (Dr. Le Duy Dung, 25 Nov meeting), the evaluation pipeline follows a strict three-tier hierarchy:

1. **Tier 1 — Deterministic Code Checks (Free, Exact, Zero Judge Noise):**
   - Numbers (exact match on integers, 0.5% tolerance on decimals), dates, entity names, computed event totals, citation existence, quote-in-chunk verification, and RBAC zero-leakage are scored **purely in Python** (`scoring.py`, `citations.py`, `validate.py`, `rbac.py`).
   - An LLM judge is *never* used where deterministic code can verify the answer.
2. **Tier 2 — Small Human / Expert Golden Set (Quality Anchor):**
   - A small, frozen set graded blind by domain experts (or team members, explicitly labelled `SIMULATED`, never reported as expert validation — `B-D22`, `D-49`).
   - Collected directly from live usage via the UI's Yes/No feedback + `graphrag.expert` ([EXPERT_PILOT.md](EXPERT_PILOT.md)).
3. **Tier 3 — Calibrated LLM-as-a-Judge (`graphrag/judge.py`, Scale Layer for Free Text & Causes):**
   - Structured JSON rubric (`factual_correctness` 0–2, `groundedness` 0–2, `completeness` 0–2, `unsupported_claims`, `verdict`, `rationale`) with per-question checkpointing.
   - **Calibration math:** On the human-graded overlap, `judge.calibrate()` computes the confusion matrix, **Cohen's $\kappa$**, **sensitivity ($Se$)**, **specificity ($Sp$)**, and the **Rogan–Gladen bias-adjusted pass rate**:
     $$\hat{p}_{\text{adj}} = \frac{\hat{p}_{\text{raw}} + Sp - 1}{Se + Sp - 1} \quad (\text{valid only when } Se + Sp > 1)$$
     with 95% deterministic bootstrap confidence intervals.
   - **Anti-circularity guard:** `judge.py` automatically detects and flags `same_model_bias_warning: true` if the judge model matches the answer model (self-preference bias). Production judge calibration on GPU uses a different model family or stronger open-weight judge, always anchored by human gold.

### Sample-Size Justification (Why Small Sets Have Wide Intervals)

At an observed accuracy of $p = 0.85$ (or defect rate $0.05$), the 95% Wilson confidence interval width shrinks with human-graded sample size $N$:

| Human-Graded Sample $N$ | 95% Wilson CI at $p = 85\%$ | 95% Wilson CI at $5\%$ defect rate | Operational Meaning |
|---:|---|---|---|
| 30 | `[68.5%, 93.8%]` (±12.7 pp) | `[1.4%, 16.5%]` | Smoke / directional only (e.g., prototype 31q) |
| 50 | `[72.7%, 92.4%]` (±9.9 pp) | `[1.6%, 14.8%]` | Minimum VPI expert pilot target |
| 100 | `[76.7%, 90.7%]` (±7.0 pp) | `[2.2%, 11.2%]` | Solid capstone defense & judge calibration set |
| 200 | `[79.4%, 89.3%]` (±5.0 pp) | `[2.7%, 9.0%]` | Enterprise pilot sign-off |
| 400 | `[81.2%, 88.2%]` (±3.5 pp) | `[3.3%, 7.6%]` | High-precision fleet reliability bound |

For A/B comparisons (e.g., Coordinator vs. Hand-routed, or fine-tuned vs. base model for anh Tuấn's research), `bench compare --stats` runs **paired McNemar's test** (exact binomial when discordant pairs $\le 25$, continuity-corrected $\chi^2$ otherwise) plus paired bootstrap diff CIs.

---

## 3. Trust at Scale (Separating Safe Abstention from Silent Errors)

A raw accuracy number like **85.7%** (`102/119` on `E33`) can mislead an enterprise buyer if it lumps *safe abstentions* ("Not stated in the reports") together with *silent wrong answers* (hallucinating a wrong depth or cost).

Track B (`eval_stats.py` and `bench report`) therefore reports **three separate reliability metrics** on every run:

| Metric | Definition | `E33` Coordinator (119q) | Why It Matters to a Decision-Maker |
|---|---|---:|---|
| **Overall Accuracy** | Correct answers + correct abstentions / total queries | `102/119` (**85.7%**, 95% CI `[78.3%, 90.9%]`) *(101/119 under B-F85 integer exactness)* | End-to-end usefulness |
| **Selective Accuracy** | Correct answers / queries where the system **chose to answer** (`status == "answered"`) | `86/89` (**96.6%**) | How trustworthy an answer is when the system doesn't abstain |
| **Silent Wrong-Value Rate** | Queries where the system stated a wrong value (`no_wrong_values == False`) | `3/119` (**2.52%**) | **Safety metric:** risk of misleading an engineer |
| **Citation Support Rate** | Answered queries whose citations pass code verification | `89/89` (**100.0%**) | Every answer points directly to verifiable source text |

### Composing Scale Reliability Across Ingestion + Answering

1. **Ingestion at 100,000 PDFs (~2,000,000 pages):** Track A's cascade (deterministic parser + cross-reader check + visual judge + human triage on flagged items) models a **94.7% reduction in human review hours** (25,000 h → 1,324.5 h) while surfacing silent table drops via provenance caveats ([EXTRACTION_AND_EVALUATION_EVIDENCE.md](tracks/A-ingestion/EXTRACTION_AND_EVALUATION_EVIDENCE.md)).
2. **Answering at 1,000–100,000 Queries:** `bench report` projects both **overall misses** (mostly safe abstentions) and **silent wrong-value risk** with 95% Wilson bounds. For high-stakes queries, users can switch to **`exact` mode** (`D-59`), which disables passage fallback and returns only verified graph facts or code-computed totals (trading coverage for near-zero hallucination).

---

## 4. Explainability & Traceability Contract

Every answer returned by `graphrag.coordinator` and `backend/app.py` carries a complete audit trail that the React UI renders alongside the answer:

1. **Source Provenance Chain:** Every citation resolves deterministically via `file_id → page → chunk_id` (`D-54`) to the exact quoted text and rendered source page image (`/v1/files/{file_id}/pages/{n}/image`).
2. **Transparent Routing & Lane Disclosure:** The response exposes `frame` (detected question kind, report type, wells, dates), `lanes` used (`passages`, `well_facts`, `events`, `reasoning`), and whether `fallback` occurred.
3. **Verifiable Computations (Events Lane):** Totals and counts (e.g., non-productive hours) are computed in Python, not generated by the LLM; the API returns the exact structured query `plan` and every underlying daily event row that summed to the total.
4. **Epistemic Separation in Causal Reasoning (`reasoning` lane):** Outputs are strictly partitioned into:
   - `stated`: causes explicitly written in a report with a verified quote in a reason/purpose clause;
   - `possible`: nearby contextual factors not stated as causes (hidden in `exact` mode);
   - `missing`: what the corpus fundamentally lacks (offset wells, pore-pressure logs, time-series drilling parameters, incident reports).
   - **Rule:** Inferred causes are *never* written back into Neo4j (`D-66`).

---

## 5. Red-Team Defense Q&A (Tough Questions & Honest Answers)

| # | Tough Question from Committee / Buyer | Direct Answer & Evidence | Remaining Gap / Next Action |
|---|---|---|---|
| **1** | *"85.7% accuracy means 14,000 wrong answers per 100k queries — why would anyone trust this?"* | Separate **safe abstention** from **silent wrong values**. On `E33`, when the system answers instead of abstaining, **selective accuracy is 96.6% (86/89)**, **100%** carry verified source citations, and only **2.52% (3/119)** had a wrong value. High-stakes users can also toggle `exact` mode (`D-59`). | Tighten silent wrong-value rate further on real VPI expert questions and calibrate abstention thresholds. |
| **2** | *"All Track B question sets were written by the team — isn't that circular?"* | Yes — we explicitly label every team set `SIMULATED` and never report it as expert validation (`B-D22`, `D-49`). We stopped long runs on team sets (`B-D51`) and built a zero-code path from live expert UI marks to frozen gold (`EXPERT_PILOT.md`). | Blocked on anh Tuấn naming 1–2 VPI drilling engineers (`Q2`) + live server hosting. |
| **3** | *"Isn't using Qwen3-8B to judge Qwen3-8B biased?"* | Yes — `judge.py` automatically emits `same_model_bias_warning: true` if judge == answer model. Our protocol requires cross-family or stronger open-weight judges on GPU, **always** calibrated against blind human gold via Cohen's $\kappa$ and Rogan–Gladen adjustment. | Run real GPU judge calibration once funding/GPU and human-graded expert subset ($N \ge 50$) arrive. |
| **4** | *"How do you prove confidential financial data (AFE costs) can't leak into an engineer's RAG answer?"* | **Security by design (`D-71`):** Track A emits fail-closed `security_metadata.jsonl` bound by SHA-256 manifest; `graphrag/rbac.py` verifies the manifest and filters chunks, facts, and events **before** BM25/vector ranking or LLM prompt assembly; `backend/app.py` enforces `X-User-Role` across all read/admin routes. `bench gate` executes `run_zero_leakage_check()` live (**0 leaked records**). | Hung (`R1`) to load `security_metadata.jsonl` into PostgreSQL and Neo4j; confirm real VPI role hierarchy with anh Tuấn (`Q16`). |
| **5** | *"Why didn't you adopt LightRAG or `neo4j-graphrag-python`, or fine-tune an LLM?"* | We benchmarked both empirically: `neo4j-graphrag-python` (`E16`) added ~4,500 tok/page with no accuracy gain; `LightRAG` (`E19`, `E21`) cost 6× prompt tokens (~15k tok/page) and scored worse (25/31 vs 28/31) on 8B models. Our 4-lane design beats both at 0 LLM calls for event graphs. Fine-tuned models plug straight into `graphrag.bench` (`D-73`). | Ready for anh Tuấn to plug in fine-tuned models via `configs/graphrag/models/` + `variants/` (`RESEARCH_BENCHMARKING_GUIDE.md`). |
| **6** | *"Why English-only when VPI is in Vietnam?"* | Drilling and daily operations reports in oil & gas are predominantly authored in English (confirmed by anh Tuấn, 25 Nov); Vi-En mixed docs occur mostly in upstream exploration/management. Language tags, `VietOCR` (CER 5.2%, `E5`), and `bge-m3` keep Vietnamese extension clean. | Add multilingual evaluation set if VPI supplies Vietnamese exploration docs later. |
| **7** | *"Are there any AGPL / commercial licensing blockers for VPI?"* | Track B, Backend, and Frontend use exclusively MIT / BSD / Apache-2.0 runtime libraries (Neo4j Community is GPLv3 server). Track A verified a clean-room `pypdfium2` (BSD/Apache) export with zero PyMuPDF/AGPL. | Khai to confirm `pymupdf` listed in `demo-v3` manifest is check-only (`C-F13`). |
| **8** | *"Why does `E33_cpu_coordinator_pool.json` say 102/119 while `log.md` says 101/119?"* | Recorded run JSONs are immutable (`R-15`). After `E33` ran, `B-F85` tightened integer scoring from 0.5% tolerance to exact match, changing 1 borderline depth answer; both the frozen JSON and the rescored total are logged transparently. | Next full run on `demo-v3` / expert set will record under the exact-integer scorer from the start. |
| **9** | *"What breaks first if PVN rolls this out to 10,000 employees?"* | Documented in `PROJECT_DESIGN.md` §11.4: (1) single `llama.cpp` slot (~4 q/min) → replace with `vLLM` continuous batching + GPU replicas; (2) in-memory BM25 & exact pgvector scan → PostgreSQL FTS + `pgvector` HNSW index with RBAC pre-filter; (3) single-node stores → HA PostgreSQL/Neo4j. | Hung to run Track C synthetic scale latency benchmark (`R6`: 10k–100k chunks with RBAC). |
| **10** | *"Your `demo-v3` adoption happened today — have you re-run `E32`/`E34` on it?"* | Not yet with an LLM: `demo-v3` passed all deterministic compatibility, 1,470-chunk parity, 206-fact, 161-event, 58/58 plan replay, FastAPI, and RBAC checks live over Tailscale (`B-F88`). LLM answer reruns await an 8B endpoint (Hung's M2 Metal port `8080`, OpenRouter, or rented GPU). | Run `E32` + `E34` on `demo-v3` as soon as port `8080` or GPU/OpenRouter is up. |
