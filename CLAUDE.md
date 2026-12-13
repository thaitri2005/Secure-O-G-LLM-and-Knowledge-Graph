# CLAUDE.md: start here

This file briefs any coding session on any machine. The repository is the project's memory: if something is not written in it, it did not happen.

## The project

- A VPI capstone: a **GraphRAG application for drilling reports**, covering end-of-well reports and daily drilling reports.
- Design: a **coordinator in front of four lanes** (passages, well facts, events, reasoning about causes) over one graph with two regions (specification §8.1, §8.5). Existing open-source GraphRAG code is used as libraries and references; no base is adopted wholesale (D-50).
- Models: **open-weight, about 8B parameters or smaller, run by the team**. Commercial APIs are never used, not even for development.
- Compute: **the team has no GPU or server of its own**. It is rented, on public data only (D-68): a cloud GPU by the hour for measurements, OpenRouter for the demo. Not the school's machines. A machine without a GPU does the short measurements. No budget is approved yet ([resource request](docs/reports/RESOURCE_REQUEST_2026-11-24.md)).
- People: advisors Dr. Le Duy Dung and MSc. Nguyen Anh Tuan ("anh Tuấn", who supervises the work). It is a capstone, not research: prefer what works, start small, keep domain depth thin.

| Person | Role | Track log |
|---|---|---|
| **Tri, the user of these sessions** | Answering engine (`graphrag/`) and the web application (`frontend/`) | [B](docs/tracks/B-graphrag/log.md) |
| Hung | Stores and backend (`platform/`, `backend/`) | [C](docs/tracks/C-storage/log.md) |
| Khai | Reading the reports (`src/graph_builder/`) | [A](docs/tracks/A-ingestion/log.md) |

## Where to read

| For | Read |
|---|---|
| Where the project stands and what is left | [Plan, current status](docs/DEVELOPMENT_PLAN.md#current-status) and [§7](docs/DEVELOPMENT_PLAN.md#7-what-to-do-now) |
| The design | [Specification](docs/PROJECT_DESIGN.md): §4.6 the second build, §7.5 the API, §8.1 coordinator and lanes, §8.5 the graph, §8.6 the reasoning lane, §13.1 decisions (D-01 to D-69) |
| What was found, decided and built, by date | The track logs above. Track B's top table is its current state |
| Every measured result | [Experiment register](docs/experiments/README.md) |
| How the engine's modules fit, and how to run it | [graphrag/README.md](graphrag/README.md) |
| Running the application, the stores, a server | [backend](backend/README.md), [frontend](frontend/README.md), [platform](platform/README.md), [deploy](deploy/README.md) |
| Turning an expert's answers into a test | [docs/EXPERT_PILOT.md](docs/EXPERT_PILOT.md) |
| What the advisors asked for | [25 November](docs/requirements/supervisor-meeting-2026-11-25.md), [9 November](docs/requirements/supervisor-meeting-2026-11-09.md), [28 October](docs/requirements/supervisor-meeting-2026-10-28.md) |
| Record-level access labels (proposed) | [RFC-K1-v1.1-RBAC-and-Provenance.md](docs/tracks/A-ingestion/RFC-K1-v1.1-RBAC-and-Provenance.md) |
| Every index | [docs/README.md](docs/README.md) |

Each kind of fact has one home (the table in docs/README.md). Link to it; do not copy it.

## Standing rules from the user

- **Log the same day.** Every finding (B-F), decision (B-D), design choice (B-C) and experiment goes into the [Track B log](docs/tracks/B-graphrag/log.md); a measurement also gets a `docs/experiments/E<n>-*.md` record and a row in the register. Project-level decisions also go into specification §13.1.
- **Keep documents readable.** Plain English, short tables and lists. When something changes, rewrite the text that describes it; do not append a note beside the old text. The log is the place for history.
- **Start small; efficiency is a headline metric.** Every run reports LLM calls, tokens, seconds and cost per page and per question, next to quality.
- **Reuse before writing.** Look at ready-made GitHub solutions close to the supervisor's description, then improve them. Any licence is fine with proper credit: keep the copyright notice and add a `NOTICE` file next to copied code.
- **No ontology work for now** (B-D25, D-52). Keep K2 thin.
- **Ignore `explorations/kg-builder/`** and **do not change `prototype/`**: the first is a teammate's exploration, the second is the baseline to beat.
- **Commits are authored as the user, with no `Co-Authored-By: Claude` or other AI attribution.** Push to `main`. Others push too: pull before pushing.
- **Say in the group chat what is being built before building in a teammate's track**, even with clearance (B-F65).
- **Simulated questions are never reported as expert validation.** Every question set so far is written by the team (B-D22). The sets in `graphrag/gold/` are frozen: a change goes into a new version.
- **Run one request at a time for measurements** (B-F19), and record the server settings, or the provider and model ID on a hosted endpoint.
- **Stint and project reports (LaTeX standard):** Every new report under `docs/reports/` (including stint reports) is authored in LaTeX from [`docs/reports/templates/report_template.tex`](docs/reports/templates/report_template.tex) and compiled with `pdflatex` (run twice) so margins, typography (`lmodern` + `T5`), headers/footers, `longtable` styling, and native TikZ/PGFPlots vector figures stay consistent across all tracks. Stint reports say what each person built (the backend is Tri's and Hung's together), do not comment on when the work happened, are written in the third person ("the team", "anh Tuấn asked"; no "you", "I" or "we"), stay short, and include diagrams of the current architecture. (Older `.md` stint reports use the legacy `scripts/render_stint_report.py` renderer and are kept as historical records only.)
- Vietnamese reports keep technical terms in English.

## What comes next for Track B

Updated 9 December 2026 ([plan §7](docs/DEVELOPMENT_PLAN.md#7-what-to-do-now)).

1. **Doable now on a laptop (no GPU, no spend):**
   - **Wire K1 `context.report_date` into `DateRouter` ([note from Track A, 13 Dec](docs/tracks/B-graphrag/note-from-track-A-2026-12-13.md)):** `graphrag/data.py` drops `context.report_date` and `retrieval.page_dates()` misses `Report For:` on 48/145 daily pages when `section_context` is on (`18/27` → `26/27` daily `hit@5` on `demo-v3` once `context.report_date` is read).
   - **RBAC consumer filter (`D-71`):** adopt Track A's [RFC-K1-v1.1-RBAC-and-Provenance.md](docs/tracks/A-ingestion/RFC-K1-v1.1-RBAC-and-Provenance.md) in `graphrag` and `backend/` (with Hung's Track C store support) and verify zero cross-role leakage.
   - **Evaluation & acceptance (`D-70`, `D-72`, `D-73`):** Track B acceptance gates (`configs/benchmarks/track_b_gates_v1.json`), statistical intervals / paired McNemar / `B0→B5` ablation / error taxonomy (`graphrag.bench report`, `compare --stats`), calibrated LLM-as-a-Judge (`graphrag.judge`), selection rationale (`docs/tracks/B-graphrag/SELECTION_RATIONALE.md`), and plug-and-play variants (`configs/graphrag/variants/`).
2. **Needs people or money:** send the [resource request](docs/reports/RESOURCE_REQUEST_2026-11-24.md) to anh Trường and the [stint report](docs/reports/stints/STINT_REPORT_2026-11-27.md) to anh Tuấn; get a hosted server and VPI domain expert names.
3. **Once a GPU or hosted endpoint is free:** run the expert question set through both paths (hand-routed and coordinator, `D-64`), calibrate the judge on human-graded answers, and collect an expert's reading of ten reasoning answers.
4. **Without a GPU:** profile `qwen3-8b.cpu`, with the server started with `--cache-ram 0` ([how](graphrag/README.md#without-a-gpu-on-linux)). Profiles are in [configs/graphrag/models/](configs/graphrag/models/README.md).

## Commands

```powershell
python -m unittest discover -s tests                       # everything; store and PDF tests skip when absent
python -m unittest discover -s tests -p "test_graphrag*.py" # the engine
python -m unittest discover -s tests -p "test_backend*.py"  # the backend
cd frontend; npm test; npm run dev:examples                 # the application on example answers, no server
python platform/run_release.py data/interim/k1/demo-v3      # load a report package into the stores; --skip-vectors with no embedding server
python -m graphrag.bench check <profile>                    # is this model usable here? then: run, compare
docker compose -f platform/docker-compose.yml --profile app --profile demo up -d --build   # the whole application, with a stub model
python deploy/smoke_test.py --url <address> --user team     # check a running application from outside; --quick asks no question
python deploy/ask_set.py --url <address> --questions <set or file> --name <result>   # a whole question set through the running application, scored
```

- The stores need `platform/.env` with the two passwords (`platform-dev` on a laptop whose stores already exist).
- On a machine short of memory, set `OPENBLAS_NUM_THREADS=1` for the tests.
- `npm run types` in `frontend/` after the API contract changes; `python -m backend.contract` regenerates the contract.

## Setting up a machine with a GPU

Every run up to E31 was made on a borrowed desktop (RTX 4080 SUPER 16 GB, Windows) with `llama.cpp`. New runs use a rented cloud GPU (same `llama.cpp` release b12015) or OpenRouter on public data only.

1. `git pull`, create `.venv` with Python 3.12, `pip install -r requirements.lock.txt` and `pip install -e .`.
2. Model files (`Qwen3-8B-Q4_K_M.gguf`, `Qwen3-4B-Instruct-2507-Q4_K_M.gguf`, `Qwen3-Embedding-0.6B-Q8_0.gguf`) and server commands (`-c 32768 -np 1 -ngl 99`) are in [graphrag/README.md](graphrag/README.md#running-locally) and [next-runs.md](docs/tracks/B-graphrag/next-runs.md).
3. Check the setup with `python -m graphrag.bench check qwen3-8b.local` and `python -m graphrag.bench run qwen3-8b.local --suite quick` (baseline E17: 28/31, wrong on q07, q25, q31).
4. Hosted instead: set `OPENROUTER_API_KEY`, use `--endpoint openrouter` or `GRAPHRAG_ROLES=deploy/models/roles.openrouter.json` (public data only).

## Useful facts

- **Chunk IDs** follow specification §5.11 as K1 version 1 writes them, for example `f62efbee00767a3e7:s6:c0` (D-54). The engine also reads version 0's `<doc_id>#c0005`.
- **Committed data:** `data/processed/gdr_chunks_full.jsonl` holds three end-of-well reports as K1 version 0 chunks (372 chunks; AK-3 is `gdr882_ak3_eowr`). Gold data for the prototype's 31 questions is in `prototype/gold/`.
- **Report packages are never committed** (B-F56). They live in ignored `data/interim/k1/`; set `GRAPHRAG_K1_CHUNKS` to a package's folder when more than one is there. The active demo package on the shared stores is `demo-v3` (1,470 chunks, B-D52 / C-D09; earlier E32–E34 runs used `demo-v2`). A record always names the release ID.
- **The fact graph** the stores load is `graphrag/results/E32_fact_graph_v2.graph.json` (206 facts, every one on a passage of the demo package).
- **Headline results so far**, all on questions written by the team, are in the [experiment register](docs/experiments/README.md) and in the "Best scores" row of the [Track B log](docs/tracks/B-graphrag/log.md#current-state). The baseline to reproduce is E17: 28/31 on the prototype's questions with Qwen3-8B.
- **PyMuPDF is AGPL** and must stay out of anything deployed; use `pypdfium2`.
- **Diagrams:** the specification's are Mermaid in the text, exported with mermaid-cli 11.17.0 ([how](docs/diagrams/README.md)); the stint report's are drawn by `scripts/stint_figures.py`.
- **Standing rule from the reviews:** what code can read from the question or the reports outranks what the model says. Every fault the real model showed was of that kind (B-F72, B-F74, B-F76).
