# Track A: ingestion and tables

**Owner (from 5 November 2026):** Khai · **Scope:** [specification §5.1](../../PROJECT_DESIGN.md#51-stages) stages 1 to 4 and §5.10; publishes the chunk package K1

This page was added by Track B on 24 November 2026 so that all three tracks can be found in one place. It only points to Track A's own files and changes none of them. Khai decides whether to keep a dated log here, as Tracks B and C do ([plan](../../DEVELOPMENT_PLAN.md#7-what-to-do-now), task D5).

| File | What it holds |
|---|---|
| **[Note of 24 November](note-from-track-B-2026-11-24.md)** | **What the second build needs from data, in order: the demo release first** |
| [Track A progress report](../../experiments/TRACK_A_PROGRESS.md) | What is implemented, what was measured on which data, and what is open, as of 9 November |
| [E30: K1 version 1 candidate](../../experiments/E30-k1-version-1-candidate.md) | The package that became the team's interface (D-54, D-57) |
| [Document ingestion guide](../../components/corpus-ingestion.md) | How the pipeline and its options work, including those added on 17 November |
| [Dependencies](../../components/dependencies.md), [model provenance](../../components/model-provenance.md) | Packages, licences and model files |
| [Quality ledger](../../components/quality-ledger.md) | The QA sidecar |
| [Note from Track B](../B-graphrag/note-for-track-A-daily-reports.md) | What the engine needs from K1 |
| [Track A log](log.md) | Every finding, decision and design choice, dated; entries A-C23 to A-D15 cover the work of 30 November to 2 December |
| [Acceptance criteria](ACCEPTANCE_CRITERIA.md) | Release gates (a) to (e4), PROPOSED thresholds tied to measured numbers, the VPI UAT checklist |
| [RFC: K1 v1.1 RBAC and provenance](RFC-K1-v1.1-RBAC-and-Provenance.md) | Sidecar format, consumer rule and query-filter contract for Track B/C (PROPOSED) |
| [VPI NDA onboarding](VPI_NDA_ONBOARDING.md) | How to run the pipeline offline on NDA documents |
| [Selection rationale and licences](SELECTION_RATIONALE_AND_LICENSES.md) | Why Docling, TableFormer and RapidOCR, with cited numbers, and the licence audit (PyMuPDF AGPL-3.0 exposure) |
| [Extraction and evaluation evidence](EXTRACTION_AND_EVALUATION_EVIDENCE.md) | Ablation, PDFium-only audit, demo candidate, blind local holdout, judge calibration and reproduction commands |
| [Architecture evidence and defense](ARCHITECTURE_EVIDENCE_AND_DEFENSE.md) | CPU measurements for individual demo-v3 components, parser modes, reader dependence, geometry tolerances, failure cases and GraphRAG consumption |
| [Cross-track enterprise benchmarks](CROSS_TRACK_ENTERPRISE_BENCHMARKS.md) | Role filtering, PostgreSQL and Neo4j parity, recorded citations, fault isolation and concurrent publication |

## Common commands

Run from the repository root with `PYTHONPATH=src` and the docling interpreter
(`explorations/ingestion/.venvs/docling/Scripts/python.exe` on Windows).

| Task | Command |
|---|---|
| Rebuild the demo release (cached conversions) | `python scripts/build_k1_demo_release.py --raw data/raw --models data/interim/ocr_models --corpus data/interim/k1-demo-corpus --k1-config configs/corpus/k1.json`. Writes `data/interim/k1/demo-v2/` and copies the verified sidecar set to `data/interim/qa/demo-v2/` (exit 1 if it cannot). Pass `--k1-config` explicitly: the script's default is the older `candidates/k1_demo_v1.json` |
| Metadata sidecars for an existing release | `python -m graph_builder.corpus sidecars <corpus> --release <release dir> --out data/interim/qa/<name>`; `k1` writes them by default (`--no-sidecars` to skip). Files: `security_metadata.jsonl` (RBAC tiers), `provenance_caveats.jsonl`, `template_decisions.json` (k1 path only), bound to the release by `sidecars-manifest.json`. Read them only through `sidecars.verify_sidecars` / `load_verified_sidecars` |
| Offline NDA mode | add `--offline` to the corpus commands (see the onboarding SOP) |
| Evaluate a release | `python scripts/evaluate_track_a_ingestion.py --gold configs/benchmarks/track_a_gold_v1.json --release data/interim/k1/demo-v2 --qa-ledger data/interim/qa/demo-v2/qa-ledger.json --sidecars data/interim/qa/demo-v2 --raw data/raw --gates configs/benchmarks/track_a_gates_v1.json --out-json <report.json> --out-md <report.md>` |
| Release checks | K1 v1 validator `graph_builder.corpus.k1_validate.summary(<release>)`; `python scripts/check_k1_graphrag_compat.py --k1 <release> --expect-events 161` (161 is the demo-v2 event count); `python scripts/compare_k1_releases.py <baseline> <release>` for byte identity. `platform/validate_k1.py` is the K1 version 0 chunk checker and fails every v1 row (ACCEPTANCE_CRITERIA 3.6) |

The demo and blind local extraction evaluations use 42 human-verified cases, 34 demo and 8 local non-demo. The
remaining 364 silver references are unevaluated. [Human review record](HUMAN_GOLD_REVIEW.md) ·
[Evidence snapshot](../../../configs/benchmarks/track_a_evidence_summary_v1.json)

The RBAC holdout covers five AK-3 appendices. [Log A-F45](log.md#a-f45)

**The options of the 17 November merge** (table joining across pages, section context, form recognition, label-value repair, page orientation) **were measured on the demo package on 25 November** ([E62](../../experiments/E62-track-a-option-measurements.md), log A-F23 to A-D08): section context and grid recovery are on, table joining stays as shipped, the others are off.
