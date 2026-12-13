# Track A acceptance criteria (K1 releases)

Status: **PROPOSED, 2 December 2026.** The thresholds below are proposals for the Track A owner to accept or change.
No gate is accepted yet. Machine thresholds: [`configs/benchmarks/track_a_gates_v1.json`](../../../configs/benchmarks/track_a_gates_v1.json)
(format `track_a_gates/1`, read by `scripts/evaluate_track_a_ingestion.py --gates`). This document is the human source;
`tests/test_track_a_acceptance_gates.py` checks that every gate id below exists in the JSON and the other way round.

## 1. What a gate result means

A gate status is one of `MET (measured)`, `NOT MET (measured)`, `NOT MEASURED` or `MET (vacuous: <reason>)`. A status is
written only from a measured number with its report path. Meeting every gate makes a release a candidate for the owner's
acceptance; it does not by itself make the release accepted, handed over, integrated or a research result. These levels
stay separate:

| Level | Meaning for a K1 release |
|---|---|
| IMPLEMENTED | Code and release exist |
| VERIFIED | Gates of section 2 measured and reproducible on the named release; regressions checked |
| TRACK A ACCEPTED | The owner accepted the evidence against these criteria (not given by any tool or agent) |
| HANDOVER READY | Versioned K1 package and sidecars validated and available to Track B/C |
| INTEGRATED | Track B/C ran their own data path on it |
| RESEARCH CLAIM SUPPORTED | Independent held-out evaluation with baseline, metrics and limitations |

Under owner decision R3-6, a named human review qualifies gold as `human_verified`. Tran Quang Khai verified 42 local
cases blind against the source PDF renders. The 34 demo and 8 local non-demo cases are development data (`design_set`).
The other 364 cases retain `silver_reference` status. [Human review record](HUMAN_GOLD_REVIEW.md) ·
[Evidence snapshot](../../../configs/benchmarks/track_a_evidence_summary_v1.json)

## 2. Gates

Historical WS2 measurement against silver references. `data/interim/k1/demo-v2` = release `20261201T201941Z-a0df9bbb7df7`, package identity `8076e9d29c78`,
`SHA256SUMS` sha256 `a0df9bbb7df7...` (17/17 files byte-identical to the read-only baseline copy
`data/interim/k1-baseline-f2d7097`). Report: `data/interim/eval/ws2-demo-v2/report.json` (git-ignored), produced by

```
python scripts/evaluate_track_a_ingestion.py --gold configs/benchmarks/track_a_gold_v1.json \
  --release data/interim/k1/demo-v2 --qa-ledger data/interim/qa/demo-v2/qa-ledger.json \
  --sidecars data/interim/qa/demo-v2 --raw data/raw --gates configs/benchmarks/track_a_gates_v1.json \
  --out-json data/interim/eval/ws2-demo-v2/report.json --out-md data/interim/eval/ws2-demo-v2/report.md
```

(exit 0). "No regression" thresholds equal the WS1 baseline report on the baseline copy
(`data/interim/eval/ws1-baseline-f2d7097/report.json`), rounded down for `>=` and up for `<=` at the fourth decimal.
"Runner" = what the `--gates` table printed on the historical WS2 run; since Chặng 2 (`A-F55`), `eval_gold.gate_metrics`
also exports `a4-gold-silent-record-drop`, `c2-forms-kv-exact` and all four `e1-*` gates (including per-record
`e1-rotated-source`), and `scripts/evaluate_track_a_ingestion.py` accepts repeated `--qa-ledger` and `--sidecars` flags
matched per release by digest and manifest identity.

| Gate | Metric (report.json) | Threshold | Kind | Measured on demo-v2 | Status |
|---|---|---|---|---|---|
| `a1-page-count-gap` | `completeness.page_count_gap` | == 0 | blocking | 0 (302/302 pages) | MET (measured) |
| `a2-held-back` | `completeness.held_back` | == 0 | blocking | 0 | MET (measured) |
| `a3-silent-empty-pages` | `completeness.silent_empty_pages` | == 0 | blocking | 0 (5 empty pages, all explained by the QA ledger `PAGE_EMPTY_EXPLAINED_BY_EXCLUSION`; without the ledger 5) | MET (measured) |
| `a4-gold-silent-record-drop` | `completeness.gold_record_drops.silent_cases` | == 0 | blocking | 1 case, 54 rows (68-32 p30-32 activity detail split into three tables) | NOT MET (measured; runner NOT MEASURED) |
| `b-native-numeric` | `agg.demo_release.native_table.numeric_exact` | >= 1.0 | blocking, no regression | 9/9 | MET (measured) |
| `b-native-dim` | `...native_table.dim_exact` | >= 0.6666 | blocking, no regression | 2/3 | MET (measured) |
| `b-native-header` | `...native_table.header` | >= 1.0 | blocking, no regression | 1.0 | MET (measured) |
| `b-native-row-drop` | `...native_table.row_drop` | <= 0.0 | blocking, no regression | 0 | MET (measured) |
| `b-multipage-numeric` | `...multipage_table.numeric_exact` | >= 0.6764 | blocking, no regression | 253/374 cells | MET (measured) |
| `b-multipage-dim` | `...multipage_table.dim_exact` | >= 0.6666 | blocking, no regression | 2/3 | MET (measured) |
| `b-multipage-header` | `...multipage_table.header` | >= 0.5 | blocking, no regression | 14/28 headers | MET (measured) |
| `b-multipage-join` | `...multipage_table.join_correct` | >= 1.0 | blocking, no regression | 14/14 joins | MET (measured) |
| `b-multipage-row-drop` | `...multipage_table.row_drop` | <= 0.5348 | blocking, no regression | 54/101 | MET (measured) |
| `b-rotated-numeric` | `...rotated_table.numeric_exact` | >= 1.0 | blocking, no regression | 18/18 | MET (measured) |
| `b-rotated-dim` | `...rotated_table.dim_exact` | >= 1.0 | blocking, no regression | 1/1 | MET (measured) |
| `b-rotated-header` | `...rotated_table.header` | >= 1.0 | blocking, no regression | 1.0 | MET (measured) |
| `b-rotated-row-drop` | `...rotated_table.row_drop` | <= 0.0 | blocking, no regression | 0 | MET (measured) |
| `b-cost-keyed` | `...cost_sensitive.keyed_exact` | >= 0.0 | blocking, no regression | 0/12 | MET (vacuous: baseline is 0, the appx 28 Cost/AFE table is not extracted as a table; runner: MET (measured)) |
| `b-page-text-recall` | `...page_text.phrase_recall` | >= 0.9072 | blocking, no regression | 88/97 | MET (measured) |
| `b-native-numeric-absolute` | `...native_table.numeric_exact` | >= 0.851 | advisory | 9/9 | MET (measured; not comparable with A-D03, see 3.2) |
| `c1-forms-fallback` | `forms.fallback_ok` | == 1.0 | blocking | 33/33 unverified forms are `generic` + `review` | MET (measured) |
| `c2-forms-kv-exact` | aggregates `rimbase_form` `kv_exact_f1` | >= 1.0 | blocking, no regression | 189/189 pairs (F1 1.0) | MET (measured; runner NOT MEASURED) |
| `d1-chunk-page-valid` | `provenance.chunk_page_valid` | == 1.0 | blocking | 1,474/1,474 chunks | MET (measured) |
| `d2-bbox-in-bounds` | `provenance.bbox_in_bounds` | == 1.0 | blocking | 19,883/19,883 boxes | MET (measured) |
| `e1-ocr-unverified` | `uncertainty.e1.ocr_unverified` | == 1.0 | blocking, consistency | 190/190 OCR-origin chunks | MET (measured; runner NOT MEASURED) |
| `e1-truncated-source-print` | `uncertainty.e1.truncated_source_print` | == 1.0 | blocking, consistency | 7/7 chunks matching the evaluator's full-line pattern | MET (measured; runner NOT MEASURED) |
| `e1-quality-review` | `uncertainty.e1.quality_review` | == 1.0 | blocking, consistency | 62/62 review chunks | MET (measured; runner NOT MEASURED) |
| `e1-rotated-source` | `uncertainty.e1.rotated_source` | == 1.0 | blocking, consistency | not computed by evaluator v1 | NOT MEASURED |
| `e2-review-on-flagged-pages` | `uncertainty.e2_review_on_flagged_pages` | == 1.0 | blocking, consistency | 0 flagged pages | MET (vacuous: 0 of 302 pages have `status != ok`; runner: NOT MEASURED) |
| `e3-ocr-origin-review` | `uncertainty.e3_ocr_origin_review` | >= 1.0 | advisory, no basis | 5/190 | NOT MET (measured) |
| `e4-triage-human-recall` | `triage.human_verified.recall` | >= 0.5 | advisory | 0 human_verified cases | NOT MEASURED |

Coverage of this run: 34 of 406 gold cases evaluated (all in the `demo_release` group); 13 `local_not_in_demo` cases and
359 `preserved_holdout` references are `NOT_IN_RELEASE`. The `ocr_scan` stratum is NOT EVALUATED (no case PDF is local).

The refreshed `demo-v2` and `demo-v3` scores are **VERIFIED · HUMAN_VERIFIED**. Both scored 97/107 on official phrase
recall (0.9065), below the existing blocking threshold of 0.9072 (diagnostic `recall_with_sections` reaches 102/107,
0.9533, showing five of the ten missing phrases live in `chunk["section"]`). On `demo-v3` with verified sidecars and
`--raw data/raw`, the `--gates` runner measures **27 MET / 3 NOT MET / 1 NOT MEASURED** (only vacuous
`e2-review-on-flagged-pages` has no flagged pages), and a clean-room `pypdfium2`-only export (`fitz` and `pymupdf`
blocked) matches dual-reader `demo-v3` across all gold metrics (401/401 numeric cells, 12/12 AFE keyed cells, 206/206
forms, 0/101 row drops, 14/14 joins including `jn-eowr-56-32-p25-26`, 286 tables). The separate local non-demo
comparison (`local-v3`, 8 PDFs, 253 pages) also uses human-verified gold (`268/393` exact numeric cells after physical
empty-column continuation alignment on `an-akutan-liner-components` at `210/210`, `0` silent empty pages with its paired
QA ledger). [Candidate and local holdout measurements](EXTRACTION_AND_EVALUATION_EVIDENCE.md)

## 3. Gate definitions

### 3.1 (a) Completeness, TC-07

Every page of every source file is in `pages.jsonl` (`page_count_gap = 0`), nothing is held back unless declared, and a
page without any chunk is either explained (QA-ledger exclusion signal or fewer than `min_page_words` text-layer words)
or counted as a silent drop. Gold record drops count rows of a gold multi-page/native table case that are absent from
the matched K1 table; the "silent" part is the part without a provenance caveat. Evaluator v1 loads the caveats but does
not match them to dropped rows, so every drop counts as silent (`caveat_part` in the report says so).

### 3.2 (b) Table and numeric accuracy per stratum

Metrics of `eval_metrics`: numeric exact (unit- and decimal-aware; `0.0` against `8.0` is a value mismatch, `8.0`
against `8.000` a precision mismatch), dimension exact, header alignment, row drop, join correctness, keyed cells and
page phrase recall, per stratum and per reference source. The blocking rule is **no regression** against the frozen
baseline report on the same gold. Absolute levels are advisory: the only absolute anchor in the repository is log.md
A-D03 (Docling fast TableFormer 85.1% mean data-cell accuracy on nine annotated tables), which used a different metric,
a different table set and a different pipeline version, so it is **not comparable** with the numbers above (design
review R3-5). The 24 November validation report (`docs/reports/track-a-validation.md`: 1,011/1,052 table cells, 96.1%,
on 24 Volve, FORGE and synthetic documents) is a separate baseline with its own scorer and reference; it is listed for
context and not merged into these gates (R3-4). The historical WS2 accuracy numbers describe consistency against
silver references. The refreshed extraction evidence reports accuracy against human-verified gold.

### 3.3 (c) Forms

KV exact recall/F1 on RIMBase header forms (`rimbase_form` stratum, the supported template `rimbase_ddr`), no
regression. Fallback on unknown templates: every form with `verified: false` has `method: generic` and its form chunk
has `quality: review`; it is never presented as verified. The fallback is checked over all forms of the release, not
only gold pages.

### 3.4 (d) Provenance

100% of chunks have a `page` among their file's pages; 100% of chunk regions, table `parts.bbox` and form
`key_bbox`/`value_bbox` lie inside `[0, width] x [0, height]` of their page (tolerance `k1_validate.TOLERANCE` = 0.01 pt).
Frame: K1 v1 boxes are in the displayed page frame of `pages.jsonl` (what a viewer shows, top-left origin). Content
printed sideways on a displayed page is not re-framed in K1 v1. The gate checks the declared frame; the
`rotated_source` caveat (provenance caveats sidecar) gives the page's upright turn and the transform
(`orientation.rotate_bbox`) so a consumer can turn a crop upright. This is a limitation of K1 v1, stated here.

### 3.5 (e) Uncertainty routing

- **(e1) Caveat sidecar completeness (consistency check).** Every chunk on an `ocr`/`hybrid` page (or with `ocr: true`)
  has `ocr_unverified`; every chunk with a whole "N records not printed" line has `truncated_source_print`; every
  `quality = review` chunk has `quality_review`; every record on a page whose **upright turn is non-zero** has
  `rotated_source` (a page with `/Rotate` whose content is already upright gets no rotation caveat, R3-12). The gate
  applies only to a verified sidecar set (`sidecars.verify_sidecars`) with `inputs.pdf_signals: evaluated`; otherwise
  the rotation part is NOT MEASURED, never MET. The caveats are generated from the same signals, so a MET here proves
  the sidecar is complete, not that the routing is right. Since `A-F55`, `eval_gold.uncertainty_routing` computes
  per-record `rotated_source` across `table`, `form` and `chunk` records when `--raw` resolves the source PDFs (and
  reports NOT MEASURED otherwise).
- **(e2) Existing low-confidence OCR signal reaches K1 `quality` (consistency check).** Every chunk on a page with
  `status != ok` (the text-plausibility signal of `process.py`) has `quality = review`. demo-v2 has no such page, so
  the gate is `MET (vacuous)`, never plain MET.
- **(e3) Uncertainty routing into K1 `quality` (measured, advisory).** Share of OCR-origin chunks with `quality = review`:
  5 of 190 on demo-v2 (the 5 come from table length, not OCR). K1 v1 has no OCR engine confidence (`pages.ocr` holds
  engine and version; chunk `ocr` is a boolean), and this work does not change K1 `quality` (byte identity). The brief's
  "quality=review for low-confidence OCR and truncated prints" is therefore **NOT MET** in K1 itself; in v1 the routing
  channel for OCR-origin and truncated records is the caveat sidecar (e1). Engine-confidence routing: NOT MEASURED,
  backlog.
- **(e4) Triage on human gold (advisory).** Recall of review flags on defective `human_verified` cases. The refreshed
  demo reports measured recall of 0.0 for both releases, below the proposed threshold of 0.5.

### 3.6 Release checks outside the evaluator

| Check | Command | Result on demo-v2 (2026-12-01/02) |
|---|---|---|
| K1 v1 package validator (the one `k1` runs before publishing) | `graph_builder.corpus.k1_validate.summary(<release>)` | pass, 0 errors, page rebuild 302/302 |
| Track C `platform/validate_k1.py` | `python platform/validate_k1.py data/interim/k1/demo-v2/chunks.jsonl` | `1474 chunks checked, 0 passed, 1474 failed`, exit 1. This is the K1 **version 0** chunk checker (schema `k1_chunk.v0`); every v1 row fails its v0 id pattern. Pre-existing at HEAD `f2d7097`, not a regression; pointing it at the v1 validator is a Track C decision |
| Track B compatibility | `python scripts/check_k1_graphrag_compat.py --k1 data/interim/k1/demo-v2 --expect-events 161` | exit 0: 1,474/1,474 rows, 288 tables, 161 events, 28 non-productive, 0 ids with `#` |
| Byte identity of default output | `python scripts/compare_k1_releases.py data/interim/k1-baseline-f2d7097 data/interim/k1/demo-v2` | 17/17 files identical, same ids and order |
| Cross-track test | `python -m unittest test_k1_cross_track_integration` | 18 tests, OK, 1 skipped (`PLATFORM_K1_DSN` not set; live store read not attempted) |

Baseline counts are 1,474 chunks, 288 tables, 127 forms and 1,168 parents (measured 30 November at HEAD `f2d7097`).
log.md A-D10 reports 1,471 / 285 / 127 / 1,165; the cause of the +3 is UNKNOWN (the A-D10 release is not on disk).

<a id="vpi-uat-checklist"></a>
## 4. VPI UAT checklist

For a VPI domain engineer, on the NDA machine, in offline NDA mode
([`VPI_NDA_ONBOARDING.md`](VPI_NDA_ONBOARDING.md); `--offline`). No VPI document, value or page image enters the
repository; only sha256 digests and verdicts leave the machine.

1. Choose 10 to 20 pages of your own reports, at least two per stratum present (native table, multi-page table, rotated
   page, RIMBase-style form, scanned page, page with cost fields). Record each file by sha256.
2. Build a K1 release with `k1 --offline` and write the sidecars (default on). Check the release validator passes.
3. For each K1 record on those pages, open the crop (page + bbox) next to the source page.
   - Numeric table cells: right / wrong (value, unit, decimals, column).
   - Form pairs: right / wrong / blank-filled (a value shown where the page prints none) / value dropped.
   - Is `quality = review` or a caveat tag (`ocr_unverified`, `truncated_source_print`, `multipage_stitch`,
     `header_carried`, `rotated_source`) present where you would not trust the output? Missing where you would?
4. Security labels: pick at least 5 records you consider cost/AFE information and 5 you consider operational. Check the
   `security_metadata.jsonl` tier of each, and check in the consuming system that `confidential_financial` records are
   hidden for the `drilling_engineer` role.
5. Write the verdicts as a `track_a_judge/1` file (`configs/benchmarks/track_a_judge.schema.json`), `kind: human`, judge
   name `vpi-uat-<initials>`, and run the evaluator with `--judge <file>` on the NDA machine only.
6. Sign-off sheet: reviewer name, date, documents (sha256 only), pass / fail per gate of section 2, comments. A named
   reviewer is what turns these cases into `human_verified` (owner decision R3-6).

## 5. Preserved held-out benchmarks (manual step)

The six preserved benchmarks (`data/interim/preserved-benchmarks/`, 359 references in the gold manifest) point to PDFs
that are not on disk. Track A tests never download. To evaluate them:

1. Download each PDF from the `source_url` recorded in its benchmark file, by hand.
2. Check its sha256 against the recorded digest; drop any file that differs.
3. Put the files under `data/raw/holdout/` (git-ignored).
4. Build the evaluation release: `python scripts/build_track_a_eval_release.py --gold configs/benchmarks/track_a_gold_v1.json
   --raw data/raw --models data/interim/ocr_models --include-preserved`, then run the evaluator on it.

Until then the `preserved_holdout` group is NOT_IN_RELEASE and no generalisation claim is made.

## 6. Limitations

- All evaluated documents are development data seen while building the pipeline; the gates show consistency and
  non-regression on that data, not accuracy on new documents.
- The local-not-in-demo evaluation release (AK-3 appendices 01, 32, 33, 36, 37, 44, the 78-32 EOWR and the 16A78-32
  drilling summary; 8 PDFs, 253 pages) initially timed out on 2 December (`A-F46`), was completed incrementally in
  `A-F50`, and reaches 4 PASS / 2 PARTIAL / 2 FAIL (`268/393` exact numeric cells, `16/111` dropped rows, `0` silent
  empty pages with paired `--qa-ledger`) after `A-F55`. Five external permit-scan cases remain NOT EVALUATED (`not_in_raw`).
- Gates (e1) and (e2) are consistency checks. The threshold for (e3) has no empirical basis. Gate (e4) measures recall against human gold.
- Historical WS2 notes in section 2 record what evaluator v1 printed on 2 December (`NOT MEASURED` in `--gates` for
  `a4`, `c2` and `e1-*`); since `A-F55`, `eval_gold.gate_metrics` exports all of them directly, leaving only vacuous
  `e2-review-on-flagged-pages` unmeasured when a release has zero `status != ok` pages.
