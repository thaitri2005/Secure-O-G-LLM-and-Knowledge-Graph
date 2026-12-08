# Track A extraction and evaluation evidence

**VERIFIED · HUMAN_VERIFIED** marks results scored against gold that Track A owner Tran Quang Khai checked blind against the source PDF renders. The review covers 42 local cases, including 34 `demo_release` and 8 `local_not_in_demo` cases. The remaining 364 `silver_reference` cases are **NOT EVALUATED** in this refresh. The [human review record](HUMAN_GOLD_REVIEW.md) documents the decisions. The [evidence snapshot](../../../configs/benchmarks/track_a_evidence_summary_v1.json) records the base commit, gold digests and input report digests. [src: docs/tracks/A-ingestion/HUMAN_GOLD_REVIEW.md; configs/benchmarks/track_a_evidence_summary_v1.json]

**VERIFIED** marks other executed checks or measurements. **INSPECTED** marks a reading of code or source evidence.

## 1. Progressive ablation

**VERIFIED · HUMAN_VERIFIED.** All stages use a common Docling Fast conversion cache. The sequence measures the effect of K1 export rules on the demo set while holding the converter and source PDFs fixed. [src: configs/benchmarks/track_a_evidence_summary_v1.json; docs/tracks/A-ingestion/HUMAN_GOLD_REVIEW.md; configs/benchmarks/track_a_ablation_v1.json]

| Profile | Numeric cells exact | Exact form pairs | Correct table joins | Phrases found | Source |
| --- | ---: | ---: | ---: | ---: | --- |
| C0 Raw Docling | 178/401 | 0/206 | 0/14 | 96/107 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| C1 Upright casing recovery | 196/401 | 0/206 | 0/14 | 96/107 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| C2 Multipage joining | 280/401 | 0/206 | 13/14 | 96/107 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| C3 Domain table repairs | 280/401 | 0/206 | 14/14 | 96/107 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| C4 Full frozen profile | 280/401 | 206/206 | 14/14 | 97/107 | `configs/benchmarks/track_a_evidence_summary_v1.json` |

Upright casing recovery and continuation joins account for the measured numeric gains. Domain repairs recover the remaining join. Form recognition is restored in the full profile, whose 17/17 files match frozen `demo-v2` byte for byte. The experiment measures cumulative effects in this order. [src: configs/benchmarks/track_a_evidence_summary_v1.json; configs/benchmarks/track_a_ablation_v1.json]

## 2. PDFium-only export and licensing

**VERIFIED · HUMAN_VERIFIED.** The clean-room worker blocked imports of `fitz` and `pymupdf` and used PDFium as the sole PDF reader for the K1 export. The export reused the existing Docling conversions and held the K1 profile fixed. The refresh checked both exports against the audit's recorded file hashes before rescoring. [src: configs/benchmarks/track_a_evidence_summary_v1.json; docs/tracks/A-ingestion/HUMAN_GOLD_REVIEW.md; scripts/run_zero_agpl_audit.py]

| Metric | Dual reader | PDFium only | Source |
| --- | ---: | ---: | --- |
| Numeric cells exact | 280/401 | 280/401 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Exact form pairs | 206/206 | 206/206 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Correct table joins | 14/14 | 13/14 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Phrases found | 97/107 | 97/107 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Exported tables | 288 | 324 | `configs/benchmarks/track_a_evidence_summary_v1.json` |

The lost join is `jn-eowr-56-32-p25-26`. Extra exported tables and the changed join warrant comparing records when switching readers. **INSPECTED.** Installed metadata records pypdfium2 as BSD-3-Clause and Apache-2.0 with dependency licences, and PyMuPDF as AGPL-3.0 or commercial. The run establishes a PyMuPDF-free K1 export path. Commercial clearance for the complete conversion environment and redistribution of cached weights is **NOT EVALUATED**. [src: configs/benchmarks/track_a_evidence_summary_v1.json; docs/components/dependencies.md:59-65; docs/tracks/A-ingestion/SELECTION_RATIONALE_AND_LICENSES.md]

## 3. Silent record drops and the demo candidate

**VERIFIED · HUMAN_VERIFIED.** The `unclaimed_source_grid` caveat is linked by document, page and region. On a guarded copy of the frozen evaluation, it surfaced the known missing activity table while 54 source rows remained absent. The candidate enables upright activity and financial summary recovery, and the activity row-drop numerator reached zero on the measured multipage grids. [src: configs/benchmarks/track_a_evidence_summary_v1.json; docs/tracks/A-ingestion/HUMAN_GOLD_REVIEW.md; configs/corpus/candidates/k1_demo_v3.json]

| Check | Frozen demo-v2 | Candidate demo-v3 | Source |
| --- | ---: | ---: | --- |
| Numeric cells exact | 280/401 | 401/401 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| AFE keyed cells exact | 0/12 | 12/12 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Multipage activity rows dropped | 54/101 | 0/101 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| `a4-gold-silent-record-drop` | NOT MET (1 case) | MET (0 cases) | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Correct table joins | 14/14 | 14/14 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Phrases found | 97/107 | 97/107 | `configs/benchmarks/track_a_evidence_summary_v1.json` |

The candidate reconstructed 302/302 pages and retained all 25 passing baseline cases. Both releases now score 0.9065 on `b-page-text-recall`, below its blocking threshold of 0.9072. The zero-drop result covers the measured demo cases. [src: configs/benchmarks/track_a_evidence_summary_v1.json]

## 4. Out-of-demo evaluation

**VERIFIED · HUMAN_VERIFIED.** The blind local comparison uses the frozen default and candidate profiles with a common, hash-verified conversion cache. [src: configs/benchmarks/track_a_evidence_summary_v1.json; docs/tracks/A-ingestion/HUMAN_GOLD_REVIEW.md; docs/tracks/A-ingestion/log.md#A-F50]

Incremental conversion completed 8/8 PDFs (253 pages) with zero errors and timeouts. The 96-page EOWR ran last and completed in 283.457 seconds under the 1,500-second limit. Both exports validated and rebuilt 253/253 pages. All six K1 record files matched byte for byte. Existing holdout annotations are tagged `design_set`. The comparison measures frozen profiles on PDFs outside the demo package. [src: configs/benchmarks/track_a_evidence_summary_v1.json; configs/benchmarks/track_a_gold_v1.json; docs/tracks/A-ingestion/log.md#A-F50]

| Local case | Exact numeric cells or form pairs, v2 | Exact numeric cells or form pairs, v3 | Observed outcome in both | Source |
| --- | ---: | ---: | --- | --- |
| `an-akutan-liner-components` | 0/210 | 0/210 | FAIL, table missing and 42/42 rows dropped | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| `an-forge16a-td-coordinates` | 10/10 | 10/10 | PASS | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| `an-forge78-daily-header-2` | 45/45 | 45/45 | PASS | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| `dg-akutan-directional-survey` | 37/37 | 37/37 | PARTIAL, 7/10 headers exact and 2/17 rows dropped | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| `dg-akutan-bit-summary` | 3/118 | 3/118 | PARTIAL, 8/9 rows dropped | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| `dg-akutan-casing` | 8/8 | 8/8 | PASS | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| `dg-akutan-cement` | 0/7 | 0/7 | FAIL, no exact numeric cells | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| `dg-akutan-mud` | 0/3 | 0/3 | FAIL, 6/24 rows dropped | `configs/benchmarks/track_a_evidence_summary_v1.json` |

Each profile scored 3 passes, 2 partials and 3 failures, with 58 rows dropped across 4 silent cases and 3 unexplained empty pages. The candidate's verified sidecar set includes template decisions for 8 documents and 1,940 security rows. Standalone regeneration matched the security and provenance files byte for byte. The 5 external `oc-e53` and `oc-e56` permit-scan cases were **NOT EVALUATED** because the local raw inventory contains no source PDFs for them. The offline `spotcheck_unseen.html` embeds the source images, candidate and baseline output, and references for all measured cases. [src: configs/benchmarks/track_a_evidence_summary_v1.json; docs/tracks/A-ingestion/log.md#A-F50; scripts/spotcheck_local_holdout.py]

The combined report evaluated 42 of 406 cases. The 364 unevaluated silver references comprise 359 `preserved_holdout` cases and the 5 external scans. The report recorded 22 gates met, 3 unmet and 6 unmeasured. The unmet gates were blocking `b-page-text-recall` and advisory `e3-ocr-origin-review` and `e4-triage-human-recall`. Package gates use the first release, `demo-v3`. [src: configs/benchmarks/track_a_evidence_summary_v1.json; src/graph_builder/corpus/eval_gold.py]

**VERIFIED.** E38 covers 79 PDFs and 229 pages across five report families, with 176 pages reserved for the new-page score and 47 regression pages. The historical default improved exact-cell probes from 15/47 to 43/47 and held new-page phrase matches at 635/999. Generic forms raised new-page phrase matches to 727/999 while retaining 43/47 exact cells. E38 uses pinned text and cell probes for its own profiles. [src: docs/experiments/E38-track-a-scale-benchmark.md]

**INSPECTED.** The separate RBAC check froze the rules before running on five AK-3 appendices. The text-layer inspection found one true positive, one true negative, three false negatives including one provisional classification, and zero false positives. [src: docs/tracks/A-ingestion/log.md#A-F45]

## 5. Judge calibration and scale projection

**VERIFIED · HUMAN_VERIFIED.** On the demo candidate, `cross_reader` scored κ = 0.6286 on 13 decisions, with 20 abstentions, defect precision of 1/2 and recall of 1/1. `qa_sidecar` scored κ = 0.1149 on 33 decisions, with defect precision of 1/3 and recall of 1/6. Coverage and case mix differ between the judges. [src: configs/benchmarks/track_a_evidence_summary_v1.json; docs/tracks/A-ingestion/HUMAN_GOLD_REVIEW.md]

On the local candidate the cross-reader scored κ = 0.3333 and detected 2/5 defects among 8 human-verified cases. The combined run scored κ = 0.4815 on 21 decisions with 20 abstentions. [src: configs/benchmarks/track_a_evidence_summary_v1.json]

The Rogan–Gladen adjustment uses `(flag rate + specificity − 1) / (sensitivity + specificity − 1)` when discrimination is positive. The refreshed demo run produced 35 flags among 408 adjudicated tables and forms. Calibration against human gold gives an adjusted demo estimate of 0.27%, with a 95% bootstrap interval of 0.00% to 10.29%. A fleet estimate requires representative calibration and observations with matched decision units. [src: configs/benchmarks/track_a_evidence_summary_v1.json; scripts/project_track_a_scale_reliability.py]

The 100,000-PDF scenario assumes 2,000,000 pages. The cascade sends 53.0% to the visual judge and models a 94.7% reduction in human review time. Hours are worker time. CPU rates draw on local measurements and the historical conversion median. GPU throughput, escalation rate and cost are scenario assumptions. [src: configs/benchmarks/track_a_evidence_summary_v1.json]

| Review mode | CPU worker-hours | GPU worker-hours | Human hours | Source |
| --- | ---: | ---: | ---: | --- |
| Human review | 2244.8 | 0.0 | 25000.0 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Visual judge | 2244.8 | 3333.3 | 0.0 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Cross-reader and visual cascade | 2302.2 | 1766.0 | 1324.5 | `configs/benchmarks/track_a_evidence_summary_v1.json` |

**NOT EVALUATED** on a rented GPU. The runner enforces a declared 8-billion-parameter budget by default, supports an OpenAI-compatible vLLM or Ollama server, and resumes from per-release atomic verdict checkpoints. It logs agreement, sensitivity, specificity, abstention, and benchmark latency, then projects throughput under the configured cost assumptions. It uses evaluated human-verified calibration when available and reports the silver calibration separately. [src: scripts/run_gpu_server_benchmarks.py; tests/test_run_gpu_server_benchmarks.py]

## 6. Reproduction

Run from the repository root in PowerShell. Set `$env:PYTHONPATH = 'src'` and `$env:PYTHONDONTWRITEBYTECODE = '1'`. Set `$python = 'explorations/ingestion/.venvs/docling/Scripts/python.exe'`. The refresh uses the existing K1 releases, local raw PDFs and the prepared conversion corpora. Run the demo comparison before the local and judge evaluations because it regenerates the candidate QA ledger. The snapshot builder uses the ignored reports as inputs.

| Outcome | Command | Source |
| --- | --- | --- |
| Progressive ablation | `& $python scripts/run_track_a_ablation.py --report-only` | `scripts/run_track_a_ablation.py` |
| PDFium-only audit | `& $python scripts/run_zero_agpl_audit.py --report-only` | `scripts/run_zero_agpl_audit.py` |
| Candidate demo comparison | `& $python scripts/run_demo_v3.py --report-only` | `scripts/run_demo_v3.py` |
| Local validation, judge, gates and HTML | `& $python scripts/run_local_holdout_eval.py --report-only` | `scripts/run_local_holdout_eval.py` |
| E38 benchmark | `& $python scripts/benchmark_track_a_scale.py --pdf-dir data/raw/track-a-scale --fetch --out data/interim/track-a-scale-repro --workers 3` | `docs/experiments/E38-track-a-scale-benchmark.md` |
| Demo cross-reader and release observations | `& $python scripts/run_track_a_judge.py --backend cross_reader --release data/interim/ablation/demo-v3 --sidecars data/interim/qa/demo-v3 --out data/interim/eval/judge-v1/cross_reader_verdicts.json --release-stats data/interim/eval/judge-v1/release_stats.json` | `scripts/run_track_a_judge.py` |
| Demo judge calibration | `& $python scripts/evaluate_track_a_ingestion.py --gold configs/benchmarks/track_a_gold_v1.json --raw data/raw --release data/interim/ablation/demo-v3 --sidecars data/interim/qa/demo-v3 --qa-ledger data/interim/qa/demo-v3/qa-ledger.json --judge data/interim/eval/judge-v1/cross_reader_verdicts.json --out-json data/interim/eval/judge-v1/report.json --out-md data/interim/eval/judge-v1/report.md` | `scripts/evaluate_track_a_ingestion.py` |
| Demo scale projection with recorded timing inputs | `& $python scripts/project_track_a_scale_reliability.py --report data/interim/eval/judge-v1/report.json --observations data/interim/eval/judge-v1/release_stats.json --timings data/interim/eval/judge-v1/capacity_timing_inputs.json --verification-status human_verified` | `scripts/project_track_a_scale_reliability.py` |
| Rented GPU benchmark with server URL in `TRACK_A_VLM_URL` and credential in `OPENAI_API_KEY` | `& $python scripts/run_gpu_server_benchmarks.py --base-url $env:TRACK_A_VLM_URL --model Qwen/Qwen2.5-VL-7B-Instruct --params-b 7 --resume` | `scripts/run_gpu_server_benchmarks.py` |
| Snapshot from measured inputs | `& $python scripts/build_track_a_evidence_summary.py` | `scripts/build_track_a_evidence_summary.py` |
| Citation audit | `& $python -m unittest tests.test_check_selection_citations` | `tests/test_check_selection_citations.py` |
