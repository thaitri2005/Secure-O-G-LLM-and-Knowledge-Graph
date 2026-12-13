# Development and delivery plan

**Version:** 3.5 · **Baseline date:** 23 October 2026 · **Last revised:** 9 December 2026
**Product target:** a GraphRAG application for drilling reports: ingestion, storage, a coordinator over two graphs and retrieval, chat and administration
**Team:** Tri, Khai, Hung · **Source of truth:** [Project specification](PROJECT_DESIGN.md) · **Direction:** the [28 October](requirements/supervisor-meeting-2026-10-28.md), [9 November](requirements/supervisor-meeting-2026-11-09.md) and [25 November](requirements/supervisor-meeting-2026-11-25.md) meetings

This plan schedules the [specification](PROJECT_DESIGN.md). It adds no scope of its own; requirement IDs (FR), gates (G1–G8), decisions (D-xx) and questions (Q1–Q16) refer to the specification. What each track found is in its own record: [Track A progress](experiments/TRACK_A_PROGRESS.md), [Track B log](tracks/B-graphrag/log.md), [Track C log](tracks/C-storage/log.md). Earlier versions of this plan are in the Git history.

## Current status

9 December 2026.

**In one paragraph.** The second build runs end to end with the real model: the demo package was built from the public PDFs, loaded into the stores with real vectors and served in containers, and the baseline, the coordinator and the reasoning lane were measured on the team's own questions. Since then the 25 November meeting changed what counts as finished: evaluation, access by role and written acceptance criteria are now first-class (D-70 to D-72), and the bench is to serve anh Tuấn's comparisons (D-73). Track A has already delivered its share (proposed gates, a person-checked gold set, an ablation, a calibrated judge, a scale projection, a selection record, an offline procedure for real documents, and a proposal for access labels). Tracks B and C have not started theirs; most of it needs no GPU ([§7.1](#71-doable-now-on-a-laptop-no-gpu-no-spend)). A server, experts and a GPU are still missing ([§7.2](#72-needs-a-person-or-money-in-order)).

| Part | State | More |
|---|---|---|
| Reading the reports (Khai) | The demo package builds with one command: AK-3, 56-32 and 68-32 end-of-well reports and AK-3's daily reports, 302 pages. Reading options measured and set (E62). Track A's gates are proposed, not accepted ([criteria](tracks/A-ingestion/ACCEPTANCE_CRITERIA.md), [evidence](tracks/A-ingestion/EXTRACTION_AND_EVALUATION_EVIDENCE.md)); `demo-v3` (1,470 chunks) is now the active package on the shared stores (C-D09, B-D52) | [Track A log](tracks/A-ingestion/log.md) |
| Stores (Hung) | PostgreSQL with pgvector and Neo4j. One command loads a package and checks each step: 161 events, 206 facts, and now a vector for every chunk, searched inside the database. They restart by themselves and report their health | [platform/README.md](../platform/README.md) |
| Engine (Tri) | A coordinator over four lanes: passages, well facts, events, reasoning about causes. Reads files or the stores. A bench checks a model, runs the measurement suite and compares runs. The baseline is reproduced on a second machine and the reasoning lane is measured; the coordinator is measured against hand-routed runs on one question set per lane (E33). All on questions the team wrote | [graphrag/README.md](../graphrag/README.md) |
| Application (Tri, Hung) | A FastAPI backend and a React frontend for non-developers, a question log that exports a test set, one shared password, all as containers. Built for one model slot: questions take turns, failures are logged and told plainly, a monitor and a backup copy are ready to switch on | [backend](../backend/README.md), [frontend](../frontend/README.md), [deploy](../deploy/README.md) |

**What is not done, and what each item waits for**

| Gap | Waits for |
|---|---|
| The coordinator is measured on questions the team wrote, one set per lane ([E33](experiments/E33-coordinator.md): 101/119 against 87/119 hand-routed). Long runs on our own questions have stopped | An expert's question set ([how it comes in](EXPERT_PILOT.md)), then a GPU to run it through both paths: the [resource request](reports/RESOURCE_REQUEST_2026-11-24.md) |
| Not on a server that others reach | The same request, or Hung's machine in the meantime |
| No domain expert has used the application or reviewed a question | The supervisor naming one or two people |
| The reasoning lane over-states: it finds the stated cause and also lists nearby events as causes ([E34](experiments/E34-reasoning-probe.md)) | An expert's reading of ten answers, and a third question set written by someone else. The smaller unit for "the problem" is built and scored on both probes |
| Evaluation, access by role and acceptance criteria exist only in Track A. Track B has no gate file, no interval or paired test on its scores, no calibrated judge for free text, and no written selection record. Track C has no gate file, and `platform/validate_k1.py` still checks K1 version 0 only | [§7.1](#71-doable-now-on-a-laptop-no-gpu-no-spend) R2 to R7 |
| Access by role is partly built: the stores hold Track A's [labels](tracks/A-ingestion/RFC-K1-v1.1-RBAC-and-Provenance.md) with no record shown beyond them (Track C log C-F14), and the engine and backend can filter by role, but the engine on the stores does not read the stores' labels yet; one shared password guards everything | Track B building the access policy from the stores (R1) |
| Four benchmark files that Track A records point to are not in the repository | Khai (R8) |

**Results so far** are in the [experiment register](experiments/README.md) and [specification §8.4](PROJECT_DESIGN.md#84-what-the-first-build-runs-today). Every question set is written by the team, and every method is tuned on one well and one report family.

**Direction** (unchanged): a GraphRAG application for drilling reports (D-36, D-40); open-weight models of about 7B or smaller, 8B at most, never commercial APIs (D-37); a coordinator that sends each question to a lane (D-58, D-64); a real application shown to domain experts early (D-60, D-65); rule-based parsing before vision models (D-63); a capstone, not research (D-41, D-44).

## 1. Planning basis

- **Team:** three students. The supervisor expects the end-to-end application in English within the first semester (D-35); hardening and scale follow in the second.
- **Compute:**
  - no GPU of the team's own: the desktop that ran every measurement up to E31 was borrowed and is not planned on (Track B log B-D42, B-D43);
  - **a machine without a GPU runs the baseline model at minutes a question** (4 cores, Track B log B-F71): enough to check the whole system with the real model and for measurements of ten to a hundred questions, not for several hundred;
  - **rented from cloud providers, on public data only (D-68):** a GPU by the hour for measurements and experiments, running our own copy of the model; a server for the stores and the application; hosted open-weight models (OpenRouter) for the demo and quick checks. None is paid for yet: the [resource plan](reports/RESOURCE_REQUEST_2026-11-24.md) asks for 5 million VND (about US$190) from the capstone funding for the next three months (Q6, Q7);
  - the school's GPUs are not planned on: the supervisor advised they are slow and awkward (24 November);
  - laptops for code, tests, Docling and the stores.
- **Data:** public only. AK-3 first, then the Utah FORGE reports already used (56-32, 68-32, 78-32). The supervisor's petroleum document, if supplied, is processed on local models only.
- **Questions:** simulated sets stand in for the expert set (Q2, D-49) and are never reported as expert validation. The application's question log is the new route to real questions (D-65).
- **Estimates:** plan week by week. Re-plan at every check-in from what was actually finished.

## 2. Team split

The first build ran as three tracks joined by files (D-48). Those tracks are closed (§3), and K1 to K5 remain the interfaces between ingestion, engine and stores.

From this stint the split follows the lines the supervisor asked for (D-46, D-65). The roles are settled for this stint (Q14): Hung and Khai agreed on 24 November, and Hung asked Tri to do part of the backend for now ([backend design](tracks/C-storage/backend-design.md); Track B log B-D40).

| Role | Owner | Owns | Interface it publishes |
|---|---|---|---|
| **Data** | Khai | PDFs to K1 packages; table and form quality; the QA sidecar; new reports | K1 releases |
| **Backend** | Hung, with Tri for now | Shared hosting of the stores; the runner from a K1 package to loaded stores and graphs; the FastAPI service; the question log | The OpenAPI file; the stores |
| **Engine** | Tri | Lanes, coordinator, answer checks, the reasoning probe; measurements | The `graphrag` library; K4 records |
| **Frontend** | Tri | The React application | — |

Engine and frontend on one person is the weak point of this split. If it slips, the frontend's first version shrinks to the chat page and the source viewer.

The split is redone every one to two weeks (D-48). Everyone joins integration, demos and documentation.

## 3. Milestones

Weeks are counted from 2 November 2026. Windows are indicative; each check-in revises them.

| Milestone | Window | Exit demo | State |
|---|---|---|---|
| **M0: Plan, access, workflow demo** | Week 1 | Tracks assigned, contracts at version 0, workflow shown | Done, except the OpenRouter account (Q6) and how rented compute is paid for (Q7) |
| **M1: First build in three tracks** | Weeks 1–4 | One-document slice from pages to cited answers | **Closed 24 November**; see below |
| **M2: Second build — one connected application** | Weeks 4–6 (24 November to 12 December) | A person outside the team opens the application, asks about AK-3, and sees the answer, the lane used, the cited page and the evidence. Everything is read from the shared stores, loaded by one command | Built and run end to end; the exit demo waits for a server and for names (§7.2) |
| **M3: Quality, access and evaluation** | Weeks 6–9 | Access by role end to end with zero leaks in the role test (D-71); acceptance criteria and tests for every part, evaluation method applied with intervals and a calibrated judge (D-70, D-72); the bench compares variants (D-73); the expert or logged questions run (G3–G7) | **Current**, starting with §7.1 |
| **M4: Full application** | Weeks 7–11 | A non-developer uploads a report, watches the run, corrects three flagged items, edits a glossary entry, asks a question and opens the cited page | Outline |
| **M5: Scale run on local models** | Weeks 10–13 | The corpus processed in checkpointed runs on a rented GPU; evaluation on held-out questions; cost and throughput report (G8) | Outline |
| **M6: Login and hardening** | Second semester | Login for users; backup and restore drills; joint evaluation on real documents if supplied, offline on the institute's terms | Outline |

![Milestone dependencies](diagrams/07-milestone-dependencies.svg)

<details>
<summary>Diagram source (Mermaid)</summary>

```mermaid
flowchart LR
    M0["M0 (done)<br/>Plan, access,<br/>workflow demo"]:::done --> M1["M1 (closed)<br/>First build:<br/>three tracks"]:::done
    M1 --> M2["M2 (now)<br/>Second build:<br/>one connected<br/>application"]:::now
    M2 --> M3["M3<br/>Quality and<br/>control"]
    M2 --> M4["M4<br/>Full<br/>application"]
    M3 --> M4
    M3 --> M5["M5<br/>Scale run on<br/>local models"]
    M4 --> M5
    M5 --> M6["M6<br/>Access control<br/>and hardening"]
    classDef done fill:#e4f3ea,stroke:#3b7d57,color:#1b2a3a
    classDef now fill:#fdf0d0,stroke:#a67512,color:#1b2a3a,stroke-width:2px
```

</details>

**Figure 7 — Milestone dependencies.** The critical path is the K1 release for the demo set → the stores loaded by one command → the engine reading the stores → the API → the frontend → domain experts using it.

### M1: how the first build closed

| Track | Exit asked | Met | Not met; where it goes |
|---|---|---|---|
| A. Ingestion and tables (Khai) | A parser choice with table scores; K1 version 1 for both documents | K1 version 1 adopted (D-57). Docling stays the general parser, with rules for known table formats. Operations Summary tables rebuilt: 81 of 81 on seen data, and 27 of 27 found on a held-out round | The document VLM comparison was not run; deferred by D-63. Tables over several pages: the shipped option joined none of ten real continuations on the demo package (E62). Generalization beyond one report family. → done in M2 (E62); generalization is M3 |
| B. GraphRAG engine (Tri) | A base, an LLM, an embedding model and a vector store chosen; K4; cost per page | Qwen3-8B, Qwen3-Embedding-0.6B and pgvector chosen. No third-party base adopted; our own two graphs instead (D-53, D-55). K4 version 0.1. Cost reported on every run | Answers on K1 version 1 and on the stores. → done in M2 (E32) |
| C. Storage and the run (Hung) | Schemas with validators; four stores loaded; page-rebuild check; one-command runner; viewer | K1 tables with constraints; loader and page rebuild; vectors; the event graph in Neo4j | The runner and the full pass through it; the viewer (Track B's local UI stood in); MinIO in use; the fact graph in Neo4j; shared hosting. → done in M2, except a shared host (§7.2) |

### M2: second build, one connected application

The design is [specification §4.6](PROJECT_DESIGN.md#46-second-build-one-connected-application), [§7.5](PROJECT_DESIGN.md#75-http-interface-design) and [§8.1](PROJECT_DESIGN.md#81-the-coordinator-and-its-lanes). What was built is in the track logs; what is open is in §7.

**Order matters more than dates.** The critical path is the K1 release for the demo set, the stores loaded by one command, the engine reading the stores, the API, the frontend, then domain experts. The frontend did not wait: it started on recorded answers as fixtures.

### M3: quality, access and evaluation

The [25 November meeting](requirements/supervisor-meeting-2026-11-25.md) asked for these to be designed in first, ahead of more features. The tasks are §7.1.

1. **Access by role** (D-71, [specification §10.3](PROJECT_DESIGN.md#103-access-by-role-security-by-design-d-71)). Labels from Track A, kept in the stores, filtered before ranking, enforced on every route, tested for leaks.
2. **Evaluation and acceptance** (D-70, D-72, [§12.2](PROJECT_DESIGN.md#122-method-how-every-part-is-evaluated-d-70-d-72-d-73)). One method for every part; gate files for Tracks B and C; intervals and a calibrated judge; one integration test across the parts.
3. **Comparison platform** (D-73). The bench takes a variant and a baseline and reports a paired difference.
4. **Questions.** Run the expert set if it has arrived; otherwise the questions domain experts typed into the application, with gold answers written from the reports.
5. **Generalization.** Reports from more than one family: the 58-32 daily reports, a different author's modern end-of-well report (Track B log B-F54), tables over several pages, and the QA thresholds calibrated on more than one family.
6. **Identity and glossary, scores and flagged items.** Link report mentions to the registry and daily reports to their well through `Document` nodes; use the glossary in the question frame; set the review threshold from a labelled sample (D-43, D-63).
7. **Lanes.** Split, merge or add lanes from what the question log shows (Q13). Decide whether the reasoning lane becomes a loop (D-64).

### M4: full application

- **End user:** well page (facts, documents, timeline of days); graph and source browsing.
- **Admin:** document upload and run status; ontology versions with validation and diff; glossary editor; flagged items with accept, correct and reject; duplicate wells; generation activation; document retirement.
- **Governance:** versions and audit of every correction and activation.
- Keep the UI plain: tables and lists before graph visualizations.

### M5: scale run on local models

Serve the chosen model ourselves (vLLM or llama.cpp) on a rented cloud GPU (D-68). Process the corpus in checkpointed runs that stop and resume across slots, then evaluate on held-out questions. Estimate first from the measured cost per page; prepare data, containers and models before the slot starts.

### M6: second semester

- Login, roles and server-side checks.
- The private-endpoint guard test.
- Backup and restore of PostgreSQL, the file store and Neo4j.
- The joint evaluation with the supervisor's document if supplied, on local models only.
- Improvements chosen from the evaluation.

## 4. Compute and cost control

| Item | Approach | Control |
|---|---|---|
| A GPU of our own | None (Track B log B-D43). Runs up to E31 were made on a borrowed desktop | Their recorded scores stand; nothing new is planned on that machine |
| Hosted open models (OpenRouter) | The demo's model and quick checks, public data only (D-68) | A cap on the account; cost per run reported (FR-30); never private data (spec §10.1); a hosted score is compared only with a baseline rerun on the same endpoint |
| A cloud GPU rented by the hour | Every measurement, experiment and large run, with our own copy of the model (D-68) | Switched off after each session; hours and cost recorded with each run; model files kept on a rented disk; one request at a time; public data only |
| School GPU slots | Not planned on (D-68) | — |
| Shared host for the stores | A rented cloud server, from student credits or the requested budget; interim: Hung's Mac over a private network, on request (Track C log C-D06 to C-D08) | Public data only; credentials outside the repository; one shared password in front of the application until login exists |

Every run reports calls, tokens, seconds and cost per page and per question next to quality. The coordinator adds one model call to lookups; that cost is measured before it is adopted (D-64).

**Scope cuts if time runs short**, in this order:

1. graph visualization;
2. the well page;
3. the reasoning lane beyond its probe;
4. the ontology assistant and extra document types;
5. corpus size.

Keep:

- citations and the source page;
- the ID scheme;
- the coordinator with its lanes;
- the question log;
- the private-data boundary.

## 5. Risks

| ID | Risk | Watch for | Mitigation | Owner |
|---|---|---|---|---|
| R-01 | A ~7B model states plausible but wrong facts | Wrong values in answers; unsupported claims in the reasoning probe | Values and citations checked in code; computed results inserted by code; facts validated before use; causes labelled stated or possible | Engine |
| R-02 | Table parsing errors propagate | Wrong cells, missing headers, lost marks | Rules for known formats with a fallback and a reason; the QA sidecar; measure on other report families | Data |
| R-03 | Methods tuned on one well do not transfer | A second report family fails | Add one new family at a time in M3; report seen and unseen data separately | Data, Engine |
| R-04 | The coordinator sends questions to the wrong lane, or trusts a field the model got wrong | A score below the hand-routed one on an expert's set; the faults of [E33](experiments/E33-coordinator.md) and [E34](experiments/E34-reasoning-probe.md) | Wells and dates read by code; the plan checked against the question; fixed fallback; a lane can be forced from the UI | Engine |
| R-05 | No GPU for the long measurement and no server others reach: no budget yet | No approval of the resource plan | Ask now (Q6, Q7). A machine without a GPU already covers the short measurements (Track B log B-F71); a hosted model for a few dollars covers an expert's set | All |
| R-06 | Hosted endpoint used on non-public data | A private file in a run | The backend's check at start: a hosted model only gets packages named as public, and any address outside the private network counts as hosted (specification §10.1) | Engine |
| R-07 | No public daily-report collection beyond AK-3 | Reasoning and event lanes stay on one well | The 58-32 daily reports; keep looking (Q5); say so in every result | Data |
| R-08 | Real questions never arrive | No expert set, and nobody uses the application | Simulated sets, labelled; put the application in front of experts early; ask at each check-in | All |
| R-09 | Scope too large for three people; engine and frontend on one person | A checkpoint missed by a week | Cut in the order of §4; shrink the frontend to chat and source viewer | All |
| R-10 | Direction drifts without contact | The 25 November meeting was the last recorded contact | Send the stint report and the three questions (§7.2, task 2); short updates every few days (D-46) | All |
| R-11 | Wrong entity merges corrupt answers | Two wells joined | Identifier and scoped-name matching only; merges always by a person | Backend |
| R-12 | The three parts drift while being connected | A K1 or API change breaks another part | K1 changes by version only; the OpenAPI file agreed first; the runner checks each step | All |
| R-13 | Data passed by hand between machines | A zip in the chat | Shared stores and a file store for K1 releases (§7.2, task 3) | Backend |
| R-14 | The demo is down, or loses the question log, and nobody notices | An expert says so first | The monitor and the backup copy off the server, switched on before the first expert gets the link (§7.3, S3); a restore check | Backend |
| R-15 | A score moves because the scorer or the facts changed, not the system | A number that differs from its record | Each record names its run files; scorer and fact-check changes are logged with what they did to recorded rows (B-F68, B-F69) | Engine |
| R-16 | A record is shown to a role that may not read it | A restricted value in an answer, a chunk, a page image or a graph fact for the wrong role | Labels checked against the release before use and denied when unverified; filtering before ranking; a role test that counts leaks and must read zero (D-71, specification §10.3) | Engine, Backend |

## 6. Working cadence (D-46)

- **Weekly check-in with the supervisor, about 30 minutes:** what was done, what is blocked, next week's plan. Bring a demo whenever something runs.
- **Group chat updates every few days:** a short message or a screenshot. Message the supervisor when there is a result worth showing; do not wait for a meeting.
- **Reports are short:** two or three slides of architecture, one sample walked through the pipeline, weak points stated, then what the team needs (9 November meeting).
- **Review.** Each change is reviewed by another student before merging to `main`.
- **Record decisions.** A supervisor decision becomes a decision in spec §13.1 in the same week. Superseded text is removed, not kept beside the new text.

### Definition of done

- Demonstrated on real data (one document at least) or a fixture.
- Another student reviewed it.
- IDs and citations resolve.
- Calls and cost reported where models are used.
- Limitations written down.

## 7. What to do now

Status on 9 December 2026. Done work is in the track logs and is not repeated here. Three kinds of work are left: what a laptop can do now, what needs a person or money, and what waits for a server or a GPU.

### 7.1 Doable now on a laptop (no GPU, no spend)

Most of this answers the [25 November meeting](requirements/supervisor-meeting-2026-11-25.md). Run the existing recorded runs through it where a task says so: they need no model.

| # | Who | Do | Decision | Done when |
|---|---|---|---|---|
| R1 | Tri, Hung | Agree Track A's [labels and RFC](tracks/A-ingestion/RFC-K1-v1.1-RBAC-and-Provenance.md). ~~Hung loads the labels into PostgreSQL and the graph~~: done, 0 records shown beyond their labels on `demo-v3` (Track C log C-C21, C-F14); Tri filters by role before ranking and before any model context; the backend takes a role | D-71 | The role test (§10.3 of the specification) leaks nothing |
| R2 | Tri | Track B's acceptance criteria: a document, a gate file and a command that checks recorded runs against it, in the form of Track A's | D-72 | The gates run on E32 to E34 |
| R3 | Tri | Statistics on recorded runs: intervals on every score, a paired test between two runs, the progressive ablation (plain retrieval, then checks, routing, facts, events, coordinator) and a count of wrong answers by cause | D-70, D-73 | One command prints them from `graphrag/results/` |
| R4 | Tri | A model judge for free text and causes, calibrated on a person-checked subset (agreement, sensitivity, specificity, bias-adjusted rate, interval). Built and tested against the stand-in model server now; run when a model is free | D-70 | The calibration is reported with sample sizes |
| R5 | Tri | Track B's selection record: models, retrievers, GraphRAG bases (E16, E19), English first, licences, as Track A's | D-72 | The document exists and its numbers link to experiments |
| R6 | Hung | ~~Track C's acceptance criteria and gate file; `platform/validate_k1.py` for K1 version 1; a speed test of the stores on a larger synthetic corpus with the role filter on~~: done, 15 / 15 gates met on `demo-v3`, gates accepted by Hung (Track C log C-C22, C-F15, C-D10) | D-72, D-70 | The gates run against the loaded stores |
| R7 | Tri, Hung, Khai | One integration test from a K1 release with its labels, through the stores and the engine, to the API | D-72 | It runs in CI with the stand-in model |
| R8 | Khai | Accept or change the [proposed gates](tracks/A-ingestion/ACCEPTANCE_CRITERIA.md); review the demo package; ~~commit the four benchmark files that Track A records still point to (`forge_ddr_holdout`, `track_a_scale_holdout`, `track_a_volve_fresh`, `track_a_validation_reference`) or remove the links~~: dead links replaced with `data/interim/preserved-benchmarks/` references per §5 of acceptance criteria (`A-F55`) | D-72 | Owner gate sign-off |
| R9 | Tri | Ask anh Tuấn what the institute's access rules look like (roles, document tiers) and what a run on real documents needs | D-71 | Q16 answered |

### 7.2 Needs a person or money, in order

| # | Who | Do | Unblocks |
|---|---|---|---|
| 1 | Tri | Send the [resource request](reports/RESOURCE_REQUEST_2026-11-24.md) to anh Trường | A server and a GPU |
| 2 | Tri | Send the [stint report](reports/stints/STINT_REPORT_2026-11-27.md) to anh Tuấn with three questions: who can try the application, what it is for, and whether a private document will come | Real questions; the purpose of use |
| 3 | Hung | ~~Say whether his machine hosts the stores and the application until there is a server~~: yes, on request in the group chat (Track C log C-D08); ~~set it up~~: done and checked from a teammate's machine (C-F12). Create the group chat's incoming webhook for the monitor | A place others reach |
| 4 | Anh Tuấn | Name one or two domain experts. Their marks in the application become the expert set ([how](EXPERT_PILOT.md)) | The first run that counts, and the judge's calibration |

### 7.3 Once there is a server (half a day, [runbook](../deploy/README.md))

| # | Do |
|---|---|
| S1 | Follow the runbook sections 1 to 9: stores, the package with its vectors, the application behind the password, the smoke test from outside |
| S2 | Set `BACKEND_PUBLIC_RELEASES=demo-v3` if the model is a hosted one; set the model time limits for the model in use |
| S3 | Switch on the backup with its copy off the server, run the restore check once, and start the monitor from another machine (runbook sections 11 and 12) |
| S4 | Hand the address and the password to the people the supervisor names |

### 7.4 Once there is a GPU (one session of a few hours, [commands](tracks/B-graphrag/next-runs.md))

| # | Do |
|---|---|
| G1 | An expert's set through both paths: `python -m graphrag.coordinator answer --questions graphrag/gold/<set>.json --k1 --name <set>`, and the same set through the application with `deploy/ask_set.py`. Confirm or drop the coordinator (D-64) |
| G2 | The whole standing measurement, only if a GPU score on the team's questions is wanted: `python -m graphrag.bench run qwen3-8b.local --suite full --k1 data/interim/k1/demo-v3` (B-D51, B-D52). Run the judge's calibration on the same session |

### 7.5 Known open items

| Item | Owner | Waits for |
|---|---|---|
| ~~The casing table's reading rule is off because it renames IDs (E62); two baseline questions lose on it~~: fixed and enabled in `configs/corpus/k1.json` preserving 278/278 `table_id`s and 990/990 text `chunk_id`s (`A-D10`) | Khai | Done |
| ~~Merged-cell text repeated in table Markdown stays off until its stacked-header guard is fixed (A-D08)~~: stacked-header guard fixed in `ingestion/tables.py` and enabled in `drilling_reports_en.json` (`A-D09`); `default.json` and `daily_reports.json` stay frozen | Khai | Done |
| The reasoning lane over-states, and a purpose such as "to stop flow" is read only after the next model run (E34, B-F87) | Tri | An expert's reading of ten answers; a third question set by someone else |
| Facts read by the model are the weak kind: the check sees how a value is written, not what it means | Tri | An expert's set |
| No test with a screen reader | Tri | Someone who uses one |

## 8. Decisions to close

| Decision | Needed by | Why |
|---|---|---|
| Where the demo runs and which model serves it (Q15) | 5 December | Domain experts must reach it without the team's laptops |
| Purpose of use and question types (Q13) | M3 | Decides how lanes are split or merged (D-58) |
| Expert question set, or which experts try the application (Q2) | M3 | Evaluation; simulated sets stand in for development only |
| Whether the coordinator is confirmed (D-64) | After an expert's set is run through both paths | On the team's questions it stays (E33): one call more on a lookup, one fewer on a total |
| Whether the reasoning lane's two-part answer is the right shape, and whether "possible factors" are wanted | When an expert reads ten answers | Decided for now: it continues as a probe ([E34](experiments/E34-reasoning-probe.md), D-66) |
| OpenRouter account owner and cap (Q6); how rented compute is paid for (Q7) | Now | Open since M0; the resource request asks |
| Public daily-report sources beyond AK-3 (Q5) | M3 | Daily reports are half of the document scope |
