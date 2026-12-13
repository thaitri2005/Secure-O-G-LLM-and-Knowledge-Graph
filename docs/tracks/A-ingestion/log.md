# Track A log

> **DRAFT, written on Khai's behalf on 24 November 2026, for Khai to correct.** It was reconstructed by a development agent working for Track B (plan work package W5, with Khai's clearance) from the repository only: the git history of the ingestion code and tests, the documents in this folder, [`docs/components/corpus-ingestion.md`](../../components/corpus-ingestion.md), [`docs/components/dependencies.md`](../../components/dependencies.md), the Track A progress report and the experiment records E5, E7, E8, E30 and E31. Nothing was taken from chat or memory. Where the repository has no number, the entry says "not recorded". Entry numbers, dates and wording are proposals: renumber, merge or delete as you see fit. From the day you accept it, this file is yours and follows the rule of the other two track logs.

Track A is ingestion and tables (owner: Khai, from 5 November 2026): Docling compared with document VLMs, multi-page tables, key-value forms, chunking; it publishes the chunk package K1. Every finding, decision, design choice and experiment of Track A goes here the same day. Entries are never renumbered or deleted. When an entry is replaced, a later entry says so and names it.

| Prefix | Kind | What it records |
|---|---|---|
| **A-F** | Finding | Something learned from reading or from a run, with its source |
| **A-D** | Decision | What we chose, and why |
| **A-C** | Design choice | How a part is built: a schema rule, a setting or an interface |
| **E** | Experiment | A link to the record in [`docs/experiments/`](../../experiments/README.md), plus one line on the outcome |

Task numbers such as A-107 or A-415 are the ones Khai's commits and documents use; they are kept so the code can be searched for them.

## Current state

| Topic | Current answer | Entry |
|---|---|---|
| K1 version 1 | The agreed interface (D-54 ids, D-57 package). Six record types, validator, `k1` command, completeness gate | A-C01, A-C06 |
| Demo release (D1, D3) | Built (`demo-v2`: the end-of-well reports of AK-3, 56-32 and 68-32, appendices 23 and 27 to 30; 8 files, 302 pages, 1,431 chunks, and 1,432 when built on Linux). Validator pass, the legacy map inside, 161 events from the package. Loaded into the stores on a cloud machine. The build script reads `configs/corpus/candidates/k1_demo_v1.json` (the settings of before 24 November), not `k1.json`: the options added to `k1.json` on 24 November never touched `demo-v2`. Rebuilt on 25 November from the cached conversions with the previous settings: 1,431 chunks, 292 tables, 94 forms, the same as `demo-v2` | A-F20 to A-F22, A-F23 |
| End-of-well chunks with a well | Optional K1 key `document_context` (off by default); on in the demo configuration | A-C17 |
| Operations Summary tables | Rebuilt from the PDF text layer when four gates pass (A-107); in `configs/corpus/k1.json` | A-C04 |
| Merged-cell text repeated in table Markdown (D4) | Stacked-header guard of `span_once_keyed` fixed in `ingestion/tables.py` (`max(_count_header_rows, declared_headers)` preserves spanned group headers such as `Coordinates` over `N-S` and `E-W`). Enabled in `configs/corpus/drilling_reports_en.json` together with `running_line_position_tolerance: 0.01`, `running_line_min_pages: 3` and `toc_leader_min_dots: 5`; `configs/corpus/default.json` and `daily_reports.json` keep their frozen fingerprints | A-F24, A-D08, A-F31, A-D09 |
| Options of 17 November | Updated on 27 November after fixing root defects: `section_context` (with `page_stamp` and colon-date patterns), `table_join` (over `docling` + `textlayer` and rotations `0/90/180/270`, joining **14 of 14** continuations on `demo-v2`, `292 -> 278` tables) and `form_blocks` (`block_only` numbering preserves **94 of 94** existing `form_id`s, adding `33` forms and `588` pairs) are ON in `k1.json`. `form_recognition`, `page_orientation` and `label_value` stay off | A-F25 to A-F28, A-D07, A-F30, A-F31, A-D09 |
| Options turned on by default on 24 November | Measured by leaving one group out on the demo release. Kept on: grid recovery (extended to `hybrid` pages and `90/180/270` upright frames, with `_k1_added` preserving **753 of 753** `:s<n>` section-parent IDs) and `table_rules.casing` (updated on 30 November to read rotated/hybrid pages upright including RIMBase `String Component Details`, keep `tables.jsonl` free of non-v1 `native_trimmed_rows`, and preserve **278 of 278** existing `table_id`s and **990 of 990** text `chunk_id`s). Turned off in `k1.json`: document type from the PDF title, numeric repair, scan grids and fields, hourly/mud/daily-log/well-completion rules, daily header and report fields. The 24 November profile is kept as `configs/corpus/candidates/k1_standard_24nov.json` | A-F29, A-D07, A-F31, A-F32, A-D10 |
| QA sidecar | Warning-only checks; thresholds noisy outside the family they were tuned on (8/20 precision on a sample) | A-C05, A-F06 |
| Runtime & tests without PyMuPDF | Production K1 modules (`text_layer`, `source_grids`, `split_rows`, `document_evidence`, `k1_export`) fall back to `pypdfium2` when PyMuPDF is absent; clean-room `pypdfium2`-only export on `demo-v3` decomposes disconnected ruled components, ignores inner cell-shading rects, and reconstructs merged header spans, reaching full parity with dual-reader `demo-v3` (`401/401` numeric cells, `12/12` keyed cells, `206/206` forms, `14/14` joins including `jn-eowr-56-32-p25-26`, `286` tables without spurious header boxes). PyMuPDF-drawing tests skip cleanly (`0` Track A failures/errors with or without PyMuPDF) | A-F10, A-C22, A-F41, A-F55 |
| Evaluation and acceptance gates | Frozen gold manifest (406 cases: 42 `human_verified` local cases, 364 `silver_reference`) and one evaluator command supporting repeated `--qa-ledger` and `--sidecars` per release; gates (a) to (e4) PROPOSED in [`ACCEPTANCE_CRITERIA.md`](ACCEPTANCE_CRITERIA.md) with thresholds in `configs/benchmarks/track_a_gates_v1.json`; `eval_gold.gate_metrics` exports `a4`, `c2` and all four `e1-*` gates (including per-record `e1-rotated-source`), measuring **27 MET / 3 NOT MET / 1 vacuous NOT MEASURED** (`e2`) on `demo-v3` | A-C23 to A-F36, A-C35, A-F44, A-F52, A-F55 |
| Metadata sidecars | `security_metadata.jsonl` (RBAC tiers), `provenance_caveats.jsonl` and `template_decisions.json` next to the QA ledger in `data/interim/qa/<release>/`, bound to the release by `sidecars-manifest.json`; K1 files unchanged (17/17 bytes). RBAC on 5 held-out AK-3 appendices: 2 of 5 files right, 3 false negatives. K1 v1.1 RFC PROPOSED | A-C26 to A-D12, A-C32, A-F43, A-F45 |
| Templates and offline NDA mode | `rimbase_ddr` profile and a content classifier in observe mode (enforcement and content typing opt-in); `--offline` guard for NDA data | A-C29 to A-F40 |
| Open | Third-party redistribution licences for the preserved benchmark manifests in git-ignored `data/interim/preserved-benchmarks/` (links in `docs/` resolved in `A-F55`), the GPU VLM comparison, external permit scans (`not_in_raw`), forms outside the RIMBase template, and owner sign-off on `ACCEPTANCE_CRITERIA.md` | A-F23 to A-F31, A-F55 |

## Before 5 November (background)

The pipeline existed before the tracks were split; these are pointers, not Track A entries.

- 22 and 23 October: PDF ingestion for the GDR end-of-well reports, chunk provenance and table structure (commits `710b782`, `b61ffd2`).
- 25 to 27 October: the generic document pipeline `graph_builder.corpus` with Vietnamese OCR, run logs and the AK-3 appendix corpus (commits `4ac8a7d` to `3f38143`; experiments [E5](../../experiments/E5-ocr-engine-benchmark.md), [E7](../../experiments/E7-corpus-pipeline-smoke.md), [E8](../../experiments/E8-ak3-appendices-corpus-run.md): 44 PDFs, 463 pages, two workers).
- 5 November: Track A moves to Khai (Track B log B-D27).

## 2026-11-07

Dates of this day follow E30 (6 and 7 November); the commits are dated 8 November.

**A-F01 (finding).** A cold conversion and a cached one gave different chunks for the same input: Docling keeps text boxes that overhang the page in the live document and clamps them in the re-read copy. Reproduced on appendix 4 (validation error `region outside page 4` and four more pages). Fixed by reading the document back from the cache on both paths; cold and cached runs then give byte-identical `chunks.jsonl`, `tables.jsonl` and `text.txt` (commit `aa0b604`; [E30](../../experiments/E30-k1-version-1-candidate.md)).

**A-C01 (design choice).** K1 version 1 package: `files`, `pages`, `parents`, `chunks`, `tables`, `forms` as JSON lines, `text/<file_id>.txt`, `manifest.json`, `SHA256SUMS`, and `legacy_chunk_ids.json` when asked. Ids `<file_id>:p<n>`, `:t<n>`, `:s<n>`, `:f<n>`, chunks `<parent>:c<n>`, no `#`. A validator checks schemas, references, offsets, page rebuild, context coverage and checksums before a release becomes current (commit `83afadc`).

**A-C02 (design choice).** Optional corpus filter `filters.keep_line_patterns`: protects lines the running-line filter would drop. `configs/corpus/daily_reports.json` keeps the weather strip (`Vis.:`, `Temp:` ...). On appendix 30 it keeps 106 lines that were dropped before, all weather labels and numbers; the other four documents are unchanged (commit `63b045c`; E30).

**A-C03 (design choice).** Form pairing ported from the ingestion exploration: the RIMBase template (at least 40% of its labels and the text `Operations Summary`) pairs labels and values from the PDF text layer. 141/141 exact pairs on the development forms, 93/93 on the held-out forms of the same template (commit `2f31f57`; E30).

**A-D01 (decision).** Generic colon pairing off (`forms.generic: false`): it reached about 61% exact pairs in the exploration. Pages that do not match the template get no form chunk (E30).

**A-F02 (finding).** The well pattern first specified, `Well (?:ID|Name):\s*(...)`, returns `Geothermal` on every page of appendices 27 and 30, because the text layer has the company name after `Well ID:`. The pattern now requires a digit in the id; a well without a digit would need another pattern (E30).

**A-D02 (decision).** `rapidocr` reads the 11 hybrid pages of the end-of-well report, because it reproduces the prototype's text. With it, 15 of the 17 chunks the prototype's gold cites are mapped to K1 ids; with `easyocr` 17 of 17. Ten of 28 text pages differ between the two engines (E30).

**A-D03 (decision).** Docling with fast TableFormer stays the table parser: 85.1% mean data-cell accuracy on nine annotated tables, against 68.9% for accurate TableFormer and 72.7% for a 1.2B document VLM (the exploration's own result, one annotator; E30).

**E30.** [K1 version 1 candidate](../../experiments/E30-k1-version-1-candidate.md): five documents of AK-3, 174 pages, 1,040 chunks, 191 tables, 81 forms; validator 0 errors, page rebuild 174/174, report date and well on 979/979 daily chunks, two exports with identical `SHA256SUMS`. Track B's readers load it.

## 2026-11-09

**A-C04 (design choice).** Operations Summary tables of RIMBase daily reports rebuilt from the PDF text layer (A-107), configured in `table_rules.operations_summary` of `configs/corpus/k1.json`: four recognition gates, self-checks, and four outcome states with a reason; Docling's table is kept when anything fails (commit `a01977d`). On 81 tables: headers right 51/81 with Docling alone, 81/81 with the rule on the data it was built on, 26/27 on the independent round 1 held-out (Track A progress report §3.2).

**A-C05 (design choice).** QA sidecar beside each release, warning-only: quality ledger, source fidelity against the PDF text layer, cross-representation, Operations margin signal, "N records not printed" annotations, explained page exclusions (A-401, A-402, A-403, A-401a, A-412, A-414; commits `2f97a80`, `0563fc0`, `bdb2f65`).

**A-F03 (finding).** Page 3 of the AK-3 end-of-well report is empty in K1 because it is a table of contents removed on purpose. The three pages with a high character ratio were false alarms caused by Markdown table syntax and by merged-cell text repeated in table Markdown. QA now reports an explained exclusion; the pipeline was not changed (progress report §3.4). Which three pages is not recorded.

**A-F04 (finding).** Source fidelity catches a fabricated sentence with a number in 158/158 cases and one changed digit in 141/157, but swapped or reordered text in 0/155; cross-representation catches a one-sided corruption in 60/60 and a consistent one in 0/60 (progress report §3.4).

**A-F05 (finding).** Parser comparison (A-501): on 10 gold tables Docling fast and accurate detect 10, Camelot stream 9, PyMuPDF 7; on the 81 Operations tables Docling fast 77, the A-107 rule 81 (built on them). The negative labels were unreliable (13 of 20 flagged pages held a table), so no false-positive rate is claimed (progress report §3.3).

**A-F06 (finding).** On four PDFs not used for tuning, 136 of 296 pages carried QA warnings and a viewed sample of 20 flagged pages gave a precision of 8/20: the thresholds are noisy outside the family they were tuned on (progress report §3.4).

**A-F07 (finding).** Multi-page table scan (A-108a): in the five RIMBase documents, 195 tables, 69 pairs of consecutive pages that both hold tables, 0 continuation candidates. Says nothing about other families (commit `270f00c`).

**A-D04 (decision).** The K1 package is shared as a zip and never committed (E30; Track B log B-F56). The branch `track-a-k1-package` was merged into `main` after Track B's review, with 614 tests passing; the id format was adopted as D-54 and the package as the interface, D-57.

**A-F08 (finding).** Known defect at this date: merged-cell text is repeated in table Markdown; listed as the first next priority (progress report §4, §7).

## 2026-11-17

Five commits (`60214e6`, `6ec7041`, `db892e7`, `7829bb8`, `49f0f88`) add options to the pipeline and to K1. **Every option is off by default**: absent from `configs/corpus/default.json` and `configs/corpus/k1.json`, and the default output is byte-identical to before on synthetic corpora (commit messages; `tests/test_options_default_off.py`). What each one does is in the [ingestion guide](../../components/corpus-ingestion.md); what was measured is below. "DEV/SEEN" means the documents the option was built on; for all of them, independent evaluation is recorded as not done.

**A-C06 (design choice).** Completeness gate for `k1` (TC-07): the export publishes only when every required document is ready; otherwise it exits with status 1, writes a failure report under `exports/.k1-failures/`, and leaves `CURRENT.json` and older releases alone. Before, it skipped such documents and published anyway. A behaviour change, not an option.

**A-C07 (design choice).** Resumable runs (C-04): four document states (completed, failed, interrupted, not started), a run marker per document, a pool that survives a dead worker; and a checked working copy of the source (REL-F1). Optional `cache.code_version` adds a hash of the processing code to the fingerprint.

**A-C08 (design choice).** Table Markdown modes `chunking.table_markdown` (corpus option, part of the fingerprint): `span_once` (A-415) writes a merged cell's text once; `span_once_keyed` (A-431) also keeps a row-spanning key cell on every row and keeps the chunk row boundaries, so chunk ids and `row_start`/`row_end` stay those of the default output. Table records do not change. Measured on a release: not recorded.

**A-C09 (design choice).** Section context (A-434), K1 option `section_context`: drops running banners, report-date stamps and e-mail addresses from `section` and `section_path`; optional numbered hierarchy. Ids, text and offsets unchanged. Measured: not recorded.

**A-C10 (design choice).** Lower form blocks (A-435), K1 option `form_blocks`: pairs the safety and weather labels below the tables by row geometry. Motivation measured on the development form pages: about 44% of the same-line `Label: value` pairs in the Docling text disagree with the PDF. Accuracy of the option itself: not recorded.

**A-C11 (design choice).** Form recognition, K1 option `form_recognition` (development candidate): header fields (`P1`) may be used in development; other regions (`P2`) are deferred and not accepted for shared configurations. An earlier internal evaluation run ended with a failed safety check whose cause is not resolved; its results were discarded. Tests use synthetic text layers only.

**A-C12 (design choice).** Tables cut by a page break (FR-25), K1 option `table_join`: joins a table ending page p with one starting page p+1 when the header repeats or the geometry and other evidence agree; otherwise keeps them apart and says why. DEV/SEEN only (50 PDFs, one annotator's gold); numbers not recorded in the guide.

**A-C13 (design choice).** Page filters, corpus options: `filters.running_line_position_tolerance` (numbers in table cells no longer lost as running lines; on DEV/SEEN restores five table-cell values on 78-32 pages 86 and 93, keeps all 1,122 furniture removals), `filters.running_line_min_pages`, `filters.toc_leader_min_dots` (C-03c; text cut with `...` was dropped as a contents line, 62 items in the 50 evaluated PDFs).

**A-C14 (design choice).** Page orientation (C-03), corpus option `analysis.page_orientation` (`flag` or `normalize`): on 9 synthetic sideways copies of three tables, Docling's table dimensions changed in 9 of 9, and in 0 of 9 copies whose `/Rotate` only compensates. The 13 rotated pages counted earlier (progress report §3.2) are the test named in task D2; the option was not measured on them.

**A-C15 (design choice).** Quarantine of uncertain text (`chunking.quarantine`, with `scan_tables`): records findings and can mark chunks `quality = review`, never changes text. Label-value repair (`chunking.label_value`, C-01c) is in the code and the tests; it is not described in the ingestion guide. Measured: DEV/SEEN only.

**A-C16 (design choice).** QA checks added: cross-representation for merged cells, label-value, form-conflict, multi-page structure and orientation, with measurement scripts (commit `db892e7`). Warning-only.

**A-D05 (decision).** PyMuPDF (AGPL-3.0 or commercial) stays out of the production path: no module under `src/graph_builder` imports it; tests and QA scripts use it through the optional extra `qa`. Whether that fits how the repository is distributed is unresolved ([dependencies](../../components/dependencies.md), checked 16 November).

**A-F09 (finding).** Still open after 17 November: which options go on (task D2) has no number on the demo release for any option.

## 2026-11-24

Entries of this day were made by the W5 work package on Khai's behalf.

**A-F10 (finding).** Two tests failed on a machine without PyMuPDF (note of 24 November): `tests/test_corpus_table_join.py` stopped at `import fitz`, and `test_broken_pdf_is_recorded_and_other_documents_survive` errored because `scripts/qa_multipage_scan.py` opens PDFs with PyMuPDF. Now `fitz` is imported optionally and only `RealPdfTests` (the one class that draws a PDF) skips with "PyMuPDF not available"; the multipage test skips the same way. Without PyMuPDF, 71 of the 75 tests of the two files run and 4 skip.

**A-F11 (finding).** Merged-cell text repeated in table Markdown (task D4) was already fixed on 17 November by `chunking.table_markdown = span_once_keyed` (A-C08); no second fix was written. A test now reproduces the repetition at the level of the chunk text with a merged header (`MergedHeaderInChunkTextTests` in `tests/test_table_markdown_keyed.py`). Measured on the demo release (A-F15), the mode against the default:

| | Default | `span_once_keyed` |
|---|---:|---:|
| Table chunks whose text changes | — | 11 (appendices 27, 28, 30), 1,470 characters fewer |
| Chunk ids, table ids, row ranges, `tables.jsonl` | — | identical |
| QA `CHAR_RATIO_HIGH` warnings | 2 (appendix 28 page 32, appendix 27 page 40) | 0 |
| Other QA signals | — | unchanged |

Whether these two pages are among the "three high character-ratio pages" of A-F03 is not recorded (A-F03 does not name them). The mode is a corpus setting, so switching it on means processing again (from the cached conversion: about 3 minutes for the six documents, no conversion).

**A-F12 (finding).** End-of-well reports name their own well only once for sure: on the cover. AK-3's report names `AK-3` on 25 of its 29 pages but also `TG-2` (7 pages) and `TG-4` (4 pages), in its text layer. The three covers in `data/raw` have three layouts: the well on the line before "End of Well Report" (AK-3), on a line of its own after it (68-32), and at the end of a line "... Well 56-32" (56-32).

**A-C17 (design choice).** Optional K1 key `document_context` (`document_types`, `pages`, `well_patterns`; off by default, enters the package identity): sets `context.well` on every chunk of a document type such as `eowr`, from the first `pages` pages of its text layer. The well is set only when exactly one distinct candidate is found; none or several leave the chunks without context and list the pages under `pages_without_context`. The types must differ from `report_context`'s. The validator then requires a well on those chunks, `context_coverage` in the manifest covers them, and the export result lists the well and its candidates per document (outside the package). No K1 field and no schema change: `context.well` already exists. The demo configuration [`configs/corpus/candidates/k1_demo_v1.json`](../../../configs/corpus/candidates/k1_demo_v1.json) is `k1.json` plus one cover pattern, which gives AK-3, 68-32 and 56-32 on the three reports.

**A-F13 (finding).** The Docling conversions of appendices 23 and 27 to 30 in the E8 corpus (`data/corpora/ak3_appendices`) can be reused: all their pages are `text` mode, so the OCR engine plays no part, and the segment files are exactly those the new page plan asks for. The new corpus with the candidate's settings (`configs/corpus/candidates/demo_corpus.json`: rapidocr, weather lines kept) has fingerprint `e99d077b7d5ffcb5`, the same as the candidate's. The end-of-well report was not converted anywhere and was converted again (29 pages, 11 with OCR, 834 s on the last attempt). Its 61 chunks equal the candidate's in id and text, and every non-table chunk of the daily reports equals the candidate's.

**A-F14 (finding).** On a 16 GB machine shared with other jobs, the end-of-well conversion stopped three times (two native crashes, exit codes 0xC0000005 and 139, and one `not enough memory`) at 93 to 98% memory load. Each run resumed from the cached segments, so no work was lost; the fourth run finished.

**A-C18 (design choice).** [`scripts/build_k1_demo_release.py`](../../../scripts/build_k1_demo_release.py) builds the demo release in one command: `init`, `add` (the end-of-well report as `gdr882_ak3_eowr`), optional reuse of text-mode segments from an earlier corpus (A-F13), `process`, `k1 --legacy-chunks`, and a copy of the release to `data/interim/k1/ak3-demo-v1/`. `scripts/check_k1_graphrag_compat.py` gains check (6): Track B's event graph built from the package alone, appendix 23 included, with `--expect-events`.

**A-F15 (finding).** Demo release `ak3-demo-v1` (task D1), release `20261124T102709Z-085c791db13e`: 6 files, 176 pages, 1,051 chunks, 197 tables, 81 forms, 933 parents; K1 schema version 1, field list unchanged. Configuration: today's `k1.json` (with the Operations Summary rule) plus `document_context`; `table_markdown` not set. The five checks of the note's Task 1:

| Check | Result |
|---|---|
| Validator | pass, 0 errors, page rebuild 176/176. A second export gives an identical `SHA256SUMS`. QA sidecar runs; validator pass |
| Daily chunks with report date and well | 981 of 981 (the candidate had 979: the Operations Summary rule rebuilds tables, which adds 2 table chunks) |
| Event graph | 161 events, no event chunk id with `#`, 28 non-productive events from appendix 23 inside the package (check (6) above). Date, times, hours, depth, activity code and non-productive code equal E31's recorded 161 events; 35 descriptions differ, by words the rule recovers ("gasoline to camp", "water pump set"). The note's literal command fails: see A-F16 |
| `legacy_chunk_ids.json` inside | Present and in `SHA256SUMS`; 60 old chunks, 49 exact, 2 near, 9 unmapped. Hung's `platform/load_k1.py`, run against a private schema that was dropped afterwards, reports "legacy map 60", rebuilds 176/176 pages from the database. Gold coverage 15 of 17, as in E30 with rapidocr (`#c0004`, `#c0005` unmapped); 17 of 17 was only reached with easyocr (A-D02) |
| End-of-well chunks with a well | 61 of 61 (`AK-3`); 0 in the database without a well |

Compatibility check: no id-format gaps in `graphrag`; BM25 over the end-of-well chunks gives hit@5 0.913, the same as E30 with rapidocr.

**A-F16 (finding).** `python -m graphrag.events build --k1` still reads appendix 23 from the corpus export `data/corpora/ak3_appendices/exports/v1` (`npt_report_inputs` in `graphrag/events.py`), with version 0 ids, even when the K1 package holds it. So the note's check "no event chunk id contains `#`" can only pass through the command after a change in `graphrag` (Track B's code), which reads appendix 23 from the package. Check (6) of the compatibility script shows that change gives 161 events with no `#`.

**A-D06 (decision, proposed for Khai).** Open for Khai under task D2: whether the demo release switches on `span_once_keyed` (A-F11 is the number for it) and whether 17 of 17 cited chunks (easyocr) matters more than the prototype's text (rapidocr, A-D02).

The entries below were made later on 24 November by the X4 work package, on Khai's behalf, **for Khai to correct**. X4 added the two other end-of-well reports to the demo package so that the fact graph's passages exist in the stores (Track B log B-F63).

**A-C19 (design choice).** The legacy chunk map covers every document of the bundle that the export holds, not only AK-3's report. `map_legacy_document` in `k1_export.py` maps each bundle document onto its own new chunks only (the same text in two reports never crosses), in doc id order; AK-3's report is still required, as before. `load_legacy_rows` takes `None` for every document. No K1 field, schema or version changed. A test exports two bundle documents with the same text and checks that each maps onto its own (`test_legacy_map_covers_every_bundle_document_in_the_export_and_never_crosses_documents` in `tests/test_corpus_k1.py`).

**A-C20 (design choice).** `scripts/build_k1_demo_release.py` now builds `demo-v2` into `data/interim/k1/demo-v2/`: the eight PDFs of `ak3-demo-v1` plus `gdr1295_56-32_eowr.pdf` and `gdr1153_68-32_eowr.pdf`. Each end-of-well report is added under its bundle doc id (`gdr882_ak3_eowr`, `gdr1295_56-32_eowr`, `gdr1153_68-32_eowr`), so the legacy map finds it. `add` runs every time and skips files already in the corpus, so a corpus built for `ak3-demo-v1` gains the two reports and keeps its conversions. `--legacy-chunks` defaults to the committed bundle. Configurations unchanged: `demo_corpus.json` and `k1_demo_v1.json` (whose cover pattern already found 56-32 and 68-32, A-C17).

**A-F19 (finding).** No conversion of the end-of-well reports could be reused. The corpus of 24 November (`data/interim/k1-demo-corpus`) is no longer on the machine. `data/interim/docling/5ebba303446ca4bb` holds whole-document conversions of the three reports from the earlier pipeline, without OCR; the seeding rule (A-F13) accepts only per-segment text-mode conversions, and the hybrid pages need OCR. So the three reports were converted again, one at a time, with the appendices' segments seeded from a copy of `data/corpora/ak3_appendices`. The run took 2,698 s (45 min) in all, on a 16 GB machine at 93 to 95% memory load, with no crash:

| Report | Pages (hybrid) | Segments | Conversion |
|---|---:|---:|---|
| 68-32 | 40 (10) | 9 | 18.5 min |
| 56-32 | 86 (49) | 24 | 19.2 min |
| AK-3 | 29 (11) | 18 | about 3.5 min |
| Appendices 23, 27 to 30 | 147 (0) | seeded | none |

Single segments took between 3 s and 419 s. The slowest ones came while other jobs held the memory.

**A-F20 (finding).** Demo release `demo-v2`, release `20261124T164744Z-6647c02f0c85` (SHA256SUMS digest `6647c02f0c85…`): 8 files, 302 pages, 1,431 chunks, 292 tables, 94 forms, 1,139 parents, nothing held back. The checks:

| Check | Result |
|---|---|
| Validator | pass, 0 errors, page rebuild 302/302 |
| QA sidecar | validator pass, source validation pass. Signals (warnings): `OCR_PAGE_NO_REFERENCE` 70, `TABLE_ORIGIN_TEXTLAYER_REBUILD` 81, `CHAR_RATIO_HIGH` 16, `TABLE_CHUNK_OVER_BUDGET` 10, `DROPPED_ITEMS_RECORDED` 8, `PAGE_EMPTY_EXPLAINED_BY_EXCLUSION` 5, `CHAR_RATIO_LOW` 3, `CHUNK_QUALITY_NOT_OK` 2, `A107_SIDECAR_MISSING` 1. Not compared with `ak3-demo-v1`'s signals |
| End-of-well chunks with a well | 441 of 441: AK-3 61, 56-32 246, 68-32 134. `document_context` found exactly one candidate on each cover |
| Daily chunks with report date and well | 981 of 981 |
| Same as `ak3-demo-v1` | AK-3's report and the five appendices give the same chunk ids and the same text, chunk for chunk |
| `scripts/check_k1_graphrag_compat.py --expect-events 161` | all six checks pass: 161 events, 28 non-productive, no `#`; BM25 hit@5 0.913 on AK-3's report; gold coverage 15 of 17, as before |

Not checked: whether a second export gives the same `SHA256SUMS`.

**A-F21 (finding).** The legacy map of `demo-v2` covers the bundle's 372 old chunks:

| Report | Old chunks | Exact | Near | Unmapped |
|---|---:|---:|---:|---:|
| AK-3 | 60 | 49 | 2 | 9 |
| 56-32 | 200 | 142 | 2 | 56 |
| 68-32 | 112 | 103 | 1 | 8 |
| All | 372 | 294 | 5 | 73 |

It reaches 36 of the 38 chunks Track B's fact graph cites. The two it does not reach are `gdr1295_56-32_eowr#c0039` and `gdr882_ak3_eowr#c0004`. Why 56-32 leaves 56 old chunks unmapped (the new parser split or merged them, or OCR on its 49 hybrid pages changed the text) was not looked into.

## 2026-11-25: the demo package built from nothing on Linux

Recorded by Track B with Khai's clearance (Track B log B-F71).

**A-F22 (finding).** `demo-v2` was built on a cloud Linux machine with 4 cores and no GPU, from an empty checkout: the three end-of-well reports downloaded from the Geothermal Data Repository and checked against their recorded SHA-256, AK-3's appendix corpus built first (44 PDFs, 463 pages, 1,775 chunks, none failed, 56 minutes, most of it one scanned 91-page appendix), then the package (15 minutes). The commands are in [next-runs.md](../B-graphrag/next-runs.md#building-the-demo-package-from-nothing-on-linux).

| | A-F20 (laptop) | Built here |
|---|---:|---:|
| Release | `20261124T164744Z-6647c02f0c85` | `20261124T185223Z-ccc792161833` |
| Files, pages | 8, 302 | 8, 302 |
| Chunks | 1,431 | **1,432** |
| Parents | 1,139 | **1,140** |
| Tables, forms | 292, 94 | 292, 94 |
| AK-3 report, 56-32, 68-32 chunks | 61, 246, 134 | 61, 246, **135** |
| Daily-report chunks | 981 | 981 |
| Old chunks mapped exactly, nearly, not at all (of 372) | 294, 5, 73 | **287, 9, 76** |

- **The package is not the same to the chunk on another machine.** The one extra chunk is in the 68-32 report, whose hybrid pages go through OCR; AK-3's report and the daily reports are identical. Not tracked down. A record that uses a package names its release ID.
- The package's own validator passes with 0 errors and 302 of 302 pages rebuilt; `scripts/check_k1_graphrag_compat.py` passes, with 161 events.
- **Gaps met on the way:** the three end-of-well PDFs have no download command under the names the build expects; the first Docling run needs `HF_HUB_OFFLINE=0`, which the notes gave only as a remedy; the appendix corpus needs `vietocr`, which is outside the lock file; `platform/validate_k1.py` is the version 0 checker and does not apply to a package. The run notes now state all four.
- `process --workers 1` did not hang; the hang after 40 documents was with two workers.

## 2026-11-25: D2 and D4 measured on the demo release

Plan tasks D2 and D4 for Khai. Method and the rules written before the numbers: [E62](../../experiments/E62-track-a-option-measurements.md). Every option or group was built once more from the cached Docling conversions of the eight demo PDFs (`demo-v2`'s files), with everything else equal. DEV data only: the generalization of every decision below is NOT EVALUATED.

**A-F23 (finding).** Baselines on the demo release, same code (main `efffa0d`), same conversions:

| | Previous settings (before 24 Nov) | Today's `k1.json` | Settings after A-D07 |
|---|---:|---:|---:|
| Chunks, tables, forms, parents | 1,431, 292, 94, 1,139 | 1,474, 298, 131, 1,182 | 1,431, 292, 94, 1,139 |
| Validator | pass | pass | pass |
| Chunks with `quality = review` | 25 | 65 | 25 |
| Daily-report chunks with report date and well | 981 of 981 | 969 of 1,024 | 981 of 981 |
| Old chunk ids mapped (exact, near, none; of 372) | 294, 5, 73 | 280, 15, 77 | 280, 15, 77 |
| QA warnings (`--fidelity --crossrep`) | 57 | 107 | 85 |
| `k1` export time, peak memory | 30 s, 205 MB | 104 s, 264 MB | 88 s, 255 MB |
| 81 Operations Summary tables | 81 | 81 identical | 81 identical |

The first column reproduces `demo-v2`. Today's `k1.json` changes 82 chunk ids of `demo-v2` (section parents are numbered again when new tables appear), moves 126 chunk ids to another page, adds 37 forms and 6 tables, writes a new optional table-part key (`native_trimmed_rows`), and leaves 55 daily-report chunks without report date and well. The compatibility check (`scripts/check_k1_graphrag_compat.py --expect-events 161`) passes on today's settings and on the settings after A-D07: 161 events, no `#`, gold coverage 15 of 17. It was not run on the first column.

**A-F24 (finding, D4).** 45 of 298 tables have merged cells (51 row-span and 159 column-span cells). Against the default, on the demo release:

| | `docling` | `span_once` | `span_once_keyed` |
|---|---:|---:|---:|
| Table chunks whose text changes | | 25 | 23 (14 tables) |
| Table chunk text, characters | 283,071 | 278,244 | 278,524 |
| `CHAR_RATIO_HIGH` warnings | 16 | 14 | 14 (appendix 28 page 32 and appendix 27 page 40 clear) |
| Chunk ids lost | | 1 (a row range moves) | 0; `tables.jsonl` identical |

All 14 changed tables were checked against the PDF text layer: a merged cell's text appears once and never zero times. One table was also read on the page image. Two tables lose information: appendix 27 page 35 and appendix 28 page 36 (survey tables) show "Coordinates" over N-S only; the E-W column loses its group label. The code decides "stacked header" from Docling's count of header rows (1 here) and not from the table record (2). Tri's statement that the mode clears both warnings and changes no id is confirmed; this defect is the cost.

**A-F25 (finding, table joining).** The shipped `table_join` found 104 candidate pairs and joined none: 94 separate, 10 uncertain (nine in the 56-32 report, one in appendix 23). All 10 uncertain pairs were looked at on the page images and all 10 are true continuations (56-32 pages 8-9, 9-10, 10-11, 14-15, 17-18, 41-42, 57-58, 80-81, 81-82; appendix 23 pages 1-2). So 0 wrong joins, 0 of 10 true continuations joined. The earlier candidate (`k1_table_join_candidate.json`, repeated-header rule) joins 3 pairs (56-32 pages 8-9, 10-11, 57-58), all correct, absorbing 3 table ids and adding 3 continuation chunk ids; nothing else changes. The 81 Operations Summary tables are identical in every run.

**A-F26 (finding, section context).** 300 chunk records change `section` or `section_path` (243 text, 57 table); ids, text and every other field stay. Sample of 38 text passages (seed 20261125, 5 per document; appendix 23 has only 3), headings judged on the PDF text layer and on the page image for 68-32: heading right 17 of 38 with the option off and 17 of 38 on (45%, interval 30% to 60%); wrong heading 14 off, 2 on; missing 3 off, 15 on; ambiguous 4 both. 12 passages go from a wrong heading (page banner, report date stamp or e-mail address) to none, 0 get worse. Not handled: the 68-32 report's sideways pages keep their page stamp as a heading (2 of 38). Labels are by one reader.

**A-F27 (finding, forms).** Scored on the 96 geometry-checked pairs of the lower form blocks (A-435 gold; appendix 27 and 28 pages, the pages the option was built on): previous settings 52 of 75 pairs right, 7 of 20 blanks right; today's settings 61 of 75 (one truncated value, "Overcast" for "Overcast / broken") and 7 of 20; with `form_blocks` 75 of 75 and 20 of 20. `form_blocks` also renames 12 form ids (the id of a form now points to another page), so it was not turned on. `form_recognition` (header-only and combined) changes nothing on the demo release. `chunking.label_value` rewrites the text of 262 chunks and marks 163 more as `review`; no pair score was made, so no decision.

**A-F28 (finding, page orientation).** The demo release has 40 pages with `/Rotate` other than 0, all in the 68-32 report (39 at 270, page 34 at 180), not 13; the other seven files have none. `flag` finds all 40 and changes nothing in K1. `normalize` turns tables of pages 17, 21 to 24 into loose text, lowers the share of PDF words found in K1 text from 97.1% to 94.6% and renames 50 chunk ids. `verify` accepts two pages (1 and 35: 27% to 43% and 87% to 91.5% of words, one more table), keeps the rest, and still renames 21 chunk ids of unchanged text. As read, the 40 sideways pages already give 97.1% of the PDF words.

**A-F29 (finding, groups).** Leave-one-out from today's settings, same conversions:

| Group left out | What changes on the demo release | Time of `k1` |
|---|---|---:|
| Document type from the PDF title (`evidence_routing`) | 27 more forms; 55 chunks gain report date and well (1,051 of 1,051 daily chunks have both) | 87 s |
| Numeric repair (4 settings) | nothing | 90 s |
| Grid recovery (source, complex, borderless, ruled panels) | 10 tables of the end-of-well reports change: every word of the 10 tables is in the PDF text, a missing column back on 56-32 page 31, a sideways table of 68-32 page 6 read as a table instead of fragments | 55 s |
| Scan grids and scan fields | nothing (no scanned table in these files) | 99 s |
| Hourly, casing, mud, daily-log and well-completion rules | 6 tables, 82 chunk ids renamed, key `parts.native_trimmed_rows` | 104 s |
| Daily header and report fields | 37 forms; 9 more pairs right, 1 truncated (A-F27) | 94 s |

Today's `k1.json` takes 104 s. Not measured: the scan group needs scanned tables, which the demo files do not have.

**A-D07 (decision, D2).** Applied literally from the rules of E62: on by default only if the validator passes, no id of an unchanged item changes, the sampled changed items include no regression and mostly improve, the 81 Operations Summary tables stay whole, time is at most 2x or the benefit is clear, and no K1 field changes. An option that does not fire has no evidence on this data and goes off unless the repository already holds evidence.

| Option or group | Decision | Reason |
|---|---|---|
| Section context | ON | A-F26 |
| Table joining | ON as shipped; ON-ONLY-FOR-CONFIG `k1_table_join_candidate.json` for the 3 correct joins | A-F25. Shipped profile joins nothing here; evidence elsewhere is E44 (development data) |
| Form blocks | OFF | 12 form ids change page (A-F27) |
| Form recognition | OFF | does not fire here |
| Page orientation (`flag`, `normalize`, `verify`) | OFF | A-F28 |
| Table Markdown modes | OFF (`docling`) | A-F24, A-D08 |
| Label-value repair | OFF | no pair score, 262 chunks rewritten |
| Document type from the PDF title | OFF | 55 daily chunks lose date and well; the 979 of 979 check fails |
| Numeric repair | OFF | does not fire here; when it fires it can write the new optional keys `numeric_repairs` and `scan_repairs`: needs a K1 version decision announced to Tri and Hung |
| Grid recovery | ON | A-F29 |
| Scan grids and scan fields | OFF | does not fire here; can write the new cell key `ocr_unreadable` (same K1 note); needs Tesseract |
| Hourly, casing, mud, daily-log, well-completion rules | OFF | ids renamed and a new K1 table-part key |
| Daily header and report fields | OFF | one truncated value in ten changed pairs; borderline (9 right, 1 truncated) |

`configs/corpus/k1.json` follows this table (commit "set reading-option defaults"). Setting an option off here means "not shared by default": each stays available through `configs/corpus/candidates/k1_standard_24nov.json`. The Current state row "All off by default" (17 November options) is replaced by the rows above.

**A-D08 (decision, D4).** `chunking.table_markdown` stays `docling`. `span_once_keyed` is the right mode once its stacked-header guard uses the table record's header rows; with that fix the two false `CHAR_RATIO_HIGH` alarms and 4,547 characters of repeated text go away without an id change. Switching the mode on is then a one-line corpus setting and a reprocessing from the cache (about 3 minutes for six documents). `span_once` is not recommended: it loses a chunk id.

**A-C21 (design choice).** The profile `main` shipped on 24 November is kept unchanged as `configs/corpus/candidates/k1_standard_24nov.json`. The tests that exercise the whole profile (`test_corpus_k1.py` fixtures, casing, hourly, report fields, form overlap, form recognition) load it; `tests/test_options_default_off.py` now states the defaults of A-D07. No source file, schema or K1 version changed.

**E62.** [Option measurements on the demo release](../../experiments/E62-track-a-option-measurements.md): the rules, the numbers and the limits behind A-F23 to A-D08.

## 2026-11-27: Multi-page tables, rotated pages, silent-error guards and K1 ID stability

**A-F30 (finding, multi-page tables; updates A-F25).** Inspecting the cached `demo-v2` conversions (`e99d077b7d5ffcb5`) and raw PDFs showed why `table_join` joined 0 pairs in A-F25 and missed the 5-page survey table on 56-32 pages 22–26:
1. `k1.json` limited `table_join.sources` to `["docling"]` and `rotations` to `[0, 270]`, skipping `textlayer`-rebuilt survey parts (`56-32` pages 22–26) and `90°/180°` rotated continuations.
2. Docling split 2-row stacked headers differently across pages (`"" / "Measured Depth"` vs `"Measured" / "Depth"`), set `b.header_rows = 0` on repeated headers (`56-32` pages 9–10), over-counted `a.header_rows = 2` (`56-32` pages 17–18), and polluted page 1's header cells with adjacent form text (`ak3_appx_23` pages 1–2).
3. Word/report PDF writers emit per-row vertical border strokes (`10–18 pt` tall) and double-line borders rather than single full-height strokes, so a single-segment height check missed physical column rulings on full-page tables.
4. Under `require_source_proof: true`, `apply_groups` cleared `marks = {}`, silently disguising `uncertain` pairs as `"single"` in `tables.jsonl`.

With these fixed in `table_join.py` and `k1.json`, `export_k1` on `demo-v2` joins **14 of 14** continuation pairs (`13` in `56-32`: pages `8-9-10`, `10-11`, `14-15`, `17-18`, `22-23-24-25-26`, `41-42`, `57-58`, `80-81-82`; `1` in `ak3_appx_23`: pages `1-2`) with **0** false joins, collapsing `292 -> 278` tables (`10` multi-page tables absorbing `14` parts). Remaining genuinely uncertain pairs in any document keep `join.status = "uncertain"`.

**A-F31 (finding, rotated pages, silent data loss and ID drift; updates A-F23, A-F24, A-F26, A-F27).**
- *Rotated & hybrid pages:* `text_layer.source_page(..., upright=True)` and `physical_box` now generalize glyph-direction upright turns across `90°`, `180°`, `270°` and sideways `0°` pages (leaving compensated `/Rotate` untouched); `report_context_fallback` and `document_evidence` read rotated pages upright; `source_grids` also inspects `hybrid` pages alongside `text` pages; `section_context` adds `page_stamp` (`Final Page 12 of 16`) and colon-date `report_date` (`Issued: 29 April 2019`) patterns for rotated/EOWR headers.
- *Stacked-header Markdown (`span_once_keyed`):* `ingestion/tables.py` now computes `stacked_headers = max(_count_header_rows(table), declared_headers)` from `table_views(table)`, keeping spanned group headers (`Coordinates` over both `N-S` and `E-W` on appendices 27 and 28).
- *Form & section ID stability:* `forms.py` marks template-matched pages that had zero header fields and gained fields only from `form_blocks` as `block_only: true` so they number after header forms (`94 of 94` existing `form_id`s preserved on `demo-v2`, `94 -> 127` forms, `4,280 -> 4,868` pairs). K1-added tables (`_k1_added = true`) no longer advance Docling section tracking in `k1_build.map_children` (`753 of 753` `:s<n>` section-parent IDs preserved).
- *Silent errors:* Swallowed exceptions in `split_rows.py`, `section_context.py`, `source_grids.py` and `text_layer.py` now record explicit diagnostic findings (`split_row_unreadable`, `unreadable_pages`, `table_findings` `detail`, `ruling_errors`).

**A-C22 (design choice, `pypdfium2` fallbacks).** When PyMuPDF (`pymupdf`) is absent, `k1_export.pdf_readers`, `split_rows`, `document_evidence` and `source_grids` fall back to `pypdfium2` instead of raising `ModuleNotFoundError` / `ValueError: This K1 profile requires PyMuPDF` or silently skipping panels. Regression suite: `tests/test_track_a_ingestion_updates.py` (14 tests; full Track A suite passes with 0 failures/errors both with and without PyMuPDF).

**A-D09 (decision).** Enable updated `table_join`, `form_blocks` and `section_context` patterns in `configs/corpus/k1.json`, and enable `table_markdown: "span_once_keyed"`, `running_line_position_tolerance: 0.01`, `running_line_min_pages: 3` and `toc_leader_min_dots: 5` in `configs/corpus/drilling_reports_en.json` (`default.json` and `daily_reports.json` stay frozen for backward fingerprint compatibility; K1 v1 schemas unchanged). On `demo-v2`: `8` files, `302` pages, `1,464` chunks, `1,158` parents, `278` tables, `127` forms; `validate_k1` 0 errors (`302/302` page rebuild, `1,014/1,014` daily-report chunks with context); `scripts/check_k1_graphrag_compat.py --expect-events 161` PASS (`161` events, `28` NPT events, `0` `#` IDs). DEV data only (`NOT EVALUATED` on independent held-out).

## 2026-11-30: K1 export caching/pre-filtering and ID-preserving upright Casing rule

**A-F32 (finding, K1 export performance and rotated/daily casing recovery; updates A-F29, A-D07).**
1. *Document-scoped PDFium & text-layer cache (`source_document_cache` in `text_layer.py`, `report_context.py`, `section_context.py`, `orientation.py`) and grid ruling pre-filter (`complex_grids.has_grid_drawings`, `source_grids.table_panels`):* Reuses one open `PdfDocument` and caches page layers/raw text across `forms`, `report_context`, `table_rules`, `source_grids`, `section_context` and `table_join` (`992 -> 302` PDFium page scans on `demo-v2`, replacing per-char `get_text_range(i, 1)` FFI calls with string indexing and halving `measure_steps` glyph calls), while skipping `table.extract()` on unmerged candidates already rejected by `geometry_gate`. Output is **100% byte-identical** (`0` dict or checksum differences vs uncached builds).
2. *Upright & schema-clean `casing_tables.py`:* Extended `casing_tables` to inspect `text` and `hybrid` pages in the upright reading frame (`90°/180°/270°`), match RIMBase `String Component Details` casing tables on casing report pages (`O.D.(ins)` header), convert recovered boxes back to displayed physical coordinates via `physical_box`, and keep trimmed-row counts in internal `_native_trimmed_rows` / `casing_findings` rather than writing `native_trimmed_rows` into `tables.jsonl` `parts`. On `demo-v2`, `casing` recovers/rebuilds **41** casing tables (`34` replaced in-place + `7` added, including the `270°` sideways `String Component Details` table `5 x 9` on `68-32` page 35 whose scrambled Docling counterpart is flagged `quality = "review"`), preserving **278 of 278** existing `table_id`s, **127 of 127** `form_id`s and **990 of 990** text `chunk_id`s.

**A-D10 (decision).** Enable `table_rules.casing` (`["daily_report", "casing_report", "eowr"]`) in `configs/corpus/k1.json` (K1 v1 schemas unchanged). On `demo-v2`: `8` files, `302` pages, `1,471` chunks, `1,165` parents, `285` tables, `127` forms; `validate_k1` 0 errors; `scripts/check_k1_graphrag_compat.py --k1 <release> --expect-events 161` PASS (`1,471/1,471` rows loaded, `285` tables, `161` events, `28` NPT events, `0` `#` IDs). DEV data only (`NOT EVALUATED` on independent held-out).

## 2026-11-30 to 2026-12-02: evaluation, acceptance gates, metadata sidecars, templates, offline mode, tool rationale

Work after the 25 November review (evaluation rigour, acceptance criteria, security by design, NDA and multi-template readiness, tool rationale, explainable provenance). Six workstreams on HEAD `f2d7097`, uncommitted at the time of writing; status of each: VERIFIED, awaiting the owner's acceptance. Evidence labels: VERIFIED (run), INSPECTED (read), REPORTED (someone else's statement), UNKNOWN. **Baseline for every comparison** (measured 30 November at `f2d7097`, cached conversions, `configs/corpus/k1.json`): demo-v2 = 8 files, 302 pages, **1,474 chunks, 1,168 parents, 288 tables, 127 forms**, package validator 0 errors, compat check 161 events; copied read-only to `data/interim/k1-baseline-f2d7097` (`SHA256SUMS` sha256 `a0df9bbb...`). A-D10 reports 1,471 / 1,165 / 285 / 127: the cause of the +3 chunks, parents and tables is UNKNOWN (the A-D10 release is not on disk to diff; text chunks 990, forms 127, casing 41 and joins 14 match). Two exports of the same corpus and config were 17/17 files byte-identical (VERIFIED).

### Evaluation framework (WS1)

**A-C23 (design choice, evaluation framework).** Two tiers: a frozen gold manifest `configs/benchmarks/track_a_gold_v1.json` (406 cases, built by `scripts/build_track_a_gold.py` from `configs/benchmarks/track_a_gold_v1.spec.json`) and one evaluator command, `scripts/evaluate_track_a_ingestion.py` (`src/graph_builder/corpus/eval_metrics.py`, `eval_gold.py`), JSON + Markdown by group, stratum, verification status and reference source. The builder reads only cited sources and, with `--raw`, the pypdfium2 text layer; it never reads K1 output (import ban tested with `ast`). `--check` rebuilds in memory and fails on drift. Owner decision R3-6 (provisional) applied: 0 cases `human_verified`, every case `silver_reference` with an `annotation_basis`; silver rows print "accuracy vs silver reference". Numeric scoring is unit- and decimal-aware (`0.0` against `8.0` is a value mismatch). Judge files (`track_a_judge/1`) are read offline only.

**A-F33 (finding, named verifier search).** Searched 30 November: `data/gold/ingestion/README.md`, `tables.json`, `pages/*.json`, `explorations/ingestion/annotations/README.md`, both `REVIEW.md`, `development/source-conventions.md` and the record fields `annotator` / `review` / `provenance`, for "verified by", "reviewed by", "reviewer", "checked by", "annotated by", "approved by", "signed". No person is named: records say "scope decisions approved by the repository owner" without a name, the held-out `REVIEW.md` column "Reviewer / date / decision" reads `Pending` in all 5 rows, and the data/gold README says "produced with AI assistance by a single annotator". Hence 0 `human_verified` cases. Flip path: one `verification_overrides` line per source class in the spec, naming the verifier, plus a rebuild.

**A-C24 (design choice, `band_tolerance_pt`).** `configs/benchmarks/track_a_eval_v1.json` `band_tolerance_pt = 2.0` (the planned start value). On the four curated text-layer pages the closest value-to-band distance is well above 2 pt (appx 28 p1 Well Mud `0`: 3.6 pt; 68-32 p35 Grade `K-55`: 9.6 pt). Not tuned: all four cases passed on the first run, and four deliberately wrong spec copies (value not printed, neighbouring column, cost digit error, a number used as a mask) each made the builder exit 1 naming the case.

**A-F34 (finding, case counts).** 406 cases: native_table 47, multipage_table 19, rotated_table 1, rimbase_form 6 (one is the 68-32 p17 duplicate page, excluded from aggregates; its 27 extra pairs are lower-block pairs outside the annotation record's header scope, no value disagreement), ocr_scan 16, cost_sensitive 3, page_text 314. 47 inline cases (42 with a local PDF), 359 external references to the preserved benchmarks (pointer + canonical digest, no values). `ocr_scan` NOT EVALUATED: no case PDF is local.

**A-F35 (finding, baseline evaluation, DEV data, silver).** On `data/interim/k1-baseline-f2d7097`: 34 of 406 cases evaluated, 372 NOT_IN_RELEASE; `report.json` byte-identical on two runs; baseline bytes unchanged. rimbase_form KV exact 189/189; cost_sensitive appx 28 p3 cost fields 7/7 and appx 27 p3 masks 10/10 (same-reader consistency), appx 28 p1 Cost/AFE table 0/12 (K1 has no table for it); rotated 68-32 p35 String Component Details 18/18 numeric (same reader); multipage joins 14/14, appx 23 NPT header 4/9, 68-32 p30-32 activity detail not one table (54/54 rows count as dropped); native tables 9/9 numeric, AK-3 EOWR abbreviations 26 rows vs 25; page phrases 88/97 (8 of 9 misses are section headings); boxes in page 19,883/19,883; 33/33 unverified forms generic + review; OCR-origin chunks with review 5/190; `review` caught 0 of 8 defective silver cases.

**A-C25 (design choice, case-to-table match; deviation from the design).** Tables must pass overlap-over-smaller-box >= `match_min_overlap`; among those, the best IoU wins (then the lower table number). Reason: on 68-32 p35 a page-wide scrambled Docling table (`t28`, overlap 0.993) beat the casing table that is the gold region (`t30`, 0.982) under plain overlap. All candidates are recorded in `matched.candidates`.

**A-F36 (finding, reader changes).** 6 cases have a K1 reader other than the manifest expects (appx 27 daily operations and 56-32 p22 survey are text-layer rebuilds; four 56-32 survey joins mix Docling and text-layer parts); their reference basis is re-derived at run time and none becomes `same_text_layer`.

### RBAC sidecar (WS3)

**A-C26 (design choice, sidecar framework).** `src/graph_builder/corpus/sidecars.py` writes versioned files outside the immutable release, by default `data/interim/qa/<release dir name>/` next to the QA ledger. One registration file per emitter under `configs/corpus/sidecar_emitters/` (`sidecar-emitter/1`, callable inside `graph_builder.corpus.`), required emitters in `configs/corpus/sidecars.json`. Write protocol: file lock, emit and validate in memory (JSON Schema + id cross-checks), temp folder, withdraw the old `sidecars-manifest.json`, data files, manifest last; a failure leaves no manifest. The manifest (`k1-sidecars/1`) binds the folder to one release (`SHA256SUMS` sha256, manifest identity) and lists sha256 and rows per file. Consumer rule, fail closed: `verify_sidecars` / `load_verified_sidecars`. Release bytes are never written (VERIFIED on the baseline copy).

**A-C27 (design choice, access classifier).** `src/graph_builder/corpus/access_control.py` + `configs/corpus/access_control.json` (`access-rules/1`): tiers `technical_standard`, `operational_internal`, `confidential_financial` with the brief's roles; baseline from `document_type` only; signals only from printed content (form fields and `reference_text`, table headers and cells, chunk lines), split at Markdown `|` then at colons, label rules anchored at the colon; currency amounts anywhere; masks (`---`, `n/a`, `*`) go to `masked_signals`. Propagation table/form <-> chunk, parent = max of children, page = max of its records. Never reads `doc_id`, file names or paths. Evidence holds rule id, label, location and value shape, never the value.

**A-F37 (finding, showcase on the baseline release).** 3,367 rows. appx 27 (no-cost edition): 0 confidential records, cost fields masked (`AFE ($)` 54, `AFE No.` 54, `Actual ($)` 81, `Daily Cost / Mud ($)` 54, `Well Cost ($)` 54). appx 28: 28 forms, 24/24 AFE tables, 52 chunks confidential. appx 29: 2 chunks; appx 30: 0; 68-32: 1 table (`t13`) + 2 chunks, no escalation through `Tel No.`; 56-32: 5 tables + 7 chunks; AK-3 EOWR and appx 23 baseline. 3 samples per file checked against the K1 text (INSPECTED).

**A-F38 (finding, rendered-page check of two RBAC samples).** 68-32 page 22 (`t13`): K1 reads `Well Cost ($): 0/0`, the page prints `Well Cost ($): ---`; the `0/0` belongs to the row below (extraction merged two rows), so `t13` is a **false positive** (over-restriction). appx 28 page 24 (`f34`): `Total Daily Rental Cost $: 0` is printed, a true positive under the printed-zero rule. Rules not changed (frozen).

**A-D11 (decision, provisional; owner to confirm).** A printed zero (`0`, `0/0`, `0.00`) under a cost or currency label counts as a value and escalates the record (design review R3-1 point 4). Effect on the baseline: appx 28 `f34` becomes `confidential_financial`.

**A-F39 (finding, frozen-rule gaps found in review).** With synthetic strings: `Daily Cost: USD 1,250` and `USD 1,250` give no signal (no `USD ` prefix in `currency_amount`); table columns headed `Cum. Cost` or `Job Cost` give no column signal. Known false negatives, not fixed (rules frozen).

**A-D12 (decision, freeze before the held-out run).** `configs/corpus/access_control.json` frozen: LF-normalised sha256 `6feccf387f23f8bd46983de356cc8a71fd26e1d0920cc21693f3b33cb6442897` (row `rules_sha256` `856a5fb6...`), expected outcomes for AK-3 appx 02, 03, 24, 25, 31 written down before any run. Result: A-F45.

**A-C28 (documentation).** [`RFC-K1-v1.1-RBAC-and-Provenance.md`](RFC-K1-v1.1-RBAC-and-Provenance.md) (PROPOSED, needs Track B/C agreement): the sidecar format and consumer rule now; a deny-by-default, filter-before-ranking query contract for Track B/C; opt-in K1 v1.1 `access` / `caveats` blocks as schema diffs only (no file under `schemas/` changed).

### Templates and offline NDA mode (WS4)

**A-C29 (design choice, `rimbase_ddr` profile and content classifier, observe by default).** `src/graph_builder/corpus/template_profiles.py` + `configs/corpus/template_profiles.json` name today's RIMBase rules `rimbase_ddr` and add a first-page classifier (DDR / EOWR / completion, English and Vietnamese with or without diacritics, vendors WellView / OpenWells / PVN, RIMBase from the forms header gate). `k1` reports `content_classification` and `template_decisions` per document (stdout and the `template_decisions.json` sidecar); K1 rows unchanged. Default rebuild vs the baseline: 17/17 files identical (`scripts/compare_k1_releases.py`, VERIFIED). On demo-v2 (DEV): agreement with the filename types 6 of 7 (appx 29, graphical, has no title phrase: UNSUPPORTED); `would_apply` 0; governed rules fired outside RIMBase spans 0 times. `title_phrase_gap_em` = 1.0 and `max_continuation_pages` = 3 were derived from DEV pages.

**A-D13 (decision, owner decision pending: content typing and enforcement stay opt-in, Q8 and Q4).** `content_document_type: true` would apply a SUPPORTED content type to default-typed documents; it does not fire on demo-v2 (`would_apply` 0), so there is no evidence for turning it on. `template_profiles.enforce`: the enforce run differs from the baseline only in `manifest.json` and `SHA256SUMS` (0 records changed, 195 `template_profile_mismatch` skip findings, none removing output). Both kept opt-in. This deviates from the brief's "RIMBase splitters run only when the page matches" (enforcement is available but not the default).

**A-C30 (design choice, offline NDA mode and sidecar CLI).** `src/graph_builder/corpus/offline_guard.py` and `configs/corpus/offline_nda.json`, flag `--offline`: offline environment variables, in-process socket block (loopback allowed), `models` / `add --url` refused, `git check-ignore` of every NDA path before any write, local weight preflight (OCR files, `docling-layout-heron`, `docling-models@v2.3.0`). Off by default. `k1` writes the metadata sidecars by default (`--no-sidecars` skips; exit 1 if they fail, release kept); new `sidecars` command. SOP: [`VPI_NDA_ONBOARDING.md`](VPI_NDA_ONBOARDING.md); every command run once on a synthetic PDF with `--offline`. Limit: in-process only, not a security boundary.

**A-F40 (finding, Docling weights).** `snapshot_download("docling-project/docling-models", local_files_only=True)` reports missing although the cache holds tag `v2.3.0` (the revision Docling 2.141.0 downloads), so preflight entries name `owner/name@revision`.

### Tool rationale and licences (WS5)

**A-C31 (design choice, licence audit).** `scripts/audit_track_a_licenses.py` reads, without installing anything, the installed metadata of 25 packages, where each imported copy lives and its pin in `requirements.lock.txt`; it flags `version_differs_from_lock`, `multiple_copies`, `not_in_lock`, `copyleft_licence` and lists local OCR model files and cached Docling weights (licence from the cached model card, else `UNKNOWN`). Output `data/interim/licenses/track_a_licenses.json` (git-ignored); two runs byte-identical. Document: [`SELECTION_RATIONALE_AND_LICENSES.md`](SELECTION_RATIONALE_AND_LICENSES.md), every number checked for occurrence in its cited source by a script.

**A-F41 (finding, PyMuPDF exposure and environment drift; updates A-D05).** The docling interpreter that built demo-v2 imports PyMuPDF 2.0 (AGPL-3.0 or commercial) from the system site-packages, not the locked 1.28.2; `pymupdf-layout` and `pymupdf4llm` 2.0 have no licence metadata; `onnxruntime` 1.24.4 is imported while the lock pins 1.31.1. The baseline manifest records `pdf_readers = {pdfium 5.14.0, pymupdf 2.0}`. 26 lazy `import pymupdf` sites in 18 files under `src/graph_builder` (13 guarded by `except ImportError`), plus 56 import lines in 41 tracked files under `scripts/` and `tests/`; A-D05 ("no module imports it") is stale. Without PyMuPDF, `source_grids` takes the PDFium-only branch, which skips the two-reader check (INSPECTED). The cross-track test passes with PyMuPDF blocked (A-C36). Whether a default `k1` build without PyMuPDF gives the same tables: NOT MEASURED.

**A-D14 (decision, PROPOSED to the owner).** Tool choices stay as recorded (A-D02, A-D03, E5). Proposed, not implemented: build releases meant for distribution in an interpreter made from the lock only, and add a pypdfium2-only comparison run of the default profile. The PyMuPDF licence question stays open for the owner (not legal advice). "RapidOCR is fine for English DDR/EOWR, confirmed by MSc. Tuan" is REPORTED.

### Provenance caveats and demo refresh (WS6)

**A-C32 (design choice, `provenance_caveats.jsonl`).** `src/graph_builder/corpus/provenance_caveats.py`, rules `configs/corpus/provenance_caveats.json`, emitter order 30 on the `k1` and standalone paths, row schema `k1-provenance-caveats/1`. One row per table, form or chunk with at least one caveat; tags `truncated_source_print` (a whole chunk line matching the release's own "records not printed" pattern; linked to the nearest table starting within 40 pt below, method and gap recorded), `ocr_unverified` (page `ocr`/`hybrid` or chunk `ocr: true`; text-layer forms and parts exempt), `quality_review`, `multipage_stitch`, `header_carried`, `join_uncertain`, `rotated_source` (page normalisation, form rotation, rotated table-rule finding, or a PDF upright turn other than 0; compensated pages excluded; `to_upright` names `orientation.rotate_bbox`). PDF signals come only from the sha256-checked corpus copy, else the manifest says `not_evaluated: <reason>`. No row means no known signal, never "verified".

**A-C33 (design choice, demo script copies the sidecar set).** `scripts/build_k1_demo_release.py --qa-out` (default `data/interim/qa/<--name>`): after copying the release it verifies `data/interim/qa/<published release dir>/` against `--out` with `verify_sidecars`, copies only the listed files plus the manifest (manifest last), re-verifies, and exits 1 with `FAIL: sidecars not copied: <reason>` otherwise.

**A-F42 (finding, demo-v2 rebuilt with the sidecar set).** Backup first: `data/interim/backup-demo-v2-20261201T193705Z/k1/` (17/17 sha256 equal). Rebuild with the baseline command (cached conversions, `process` 0 done / 8 skipped), real path `data/interim/k1/demo-v2/` (the path `data/interim/k1-run/demo-v2` does not exist). Release `20261201T201941Z-a0df9bbb7df7`: 8 files, 302 pages, 1,474 chunks, 1,168 parents, 288 tables, 127 forms, 0 held back; **17/17 files byte-identical** to the baseline, same ids and order. Package validator 0 errors, page rebuild 302/302; `check_k1_graphrag_compat.py --k1 data/interim/k1/demo-v2 --expect-events 161` exit 0 (1,474/1,474 rows, 288 tables, 161 events, 28 non-productive, 0 `#` ids). `platform/validate_k1.py` on `chunks.jsonl`: `1474 chunks checked, 0 passed, 1474 failed`, unchanged from HEAD (it is the K1 version 0 chunk checker; see A-D15). `data/interim/qa/demo-v2/` holds the QA ledger plus `security_metadata.jsonl` (3,367 rows), `provenance_caveats.jsonl` (486 rows), `template_decisions.json` and the manifest; `verify_sidecars` ok. Wall time 2,577 s against 424 s at baseline on a loaded machine; the sidecar step took about 34 s; cause of the slower export UNKNOWN.

**A-F43 (finding, caveat magnitudes on demo-v2, DEV).** 567 caveats on 486 records: `ocr_unverified` 190 chunks / 26 tables (70 hybrid pages); `quality_review` 62 chunks, 33 forms, 14 tables; `multipage_stitch` 10 tables / 32 chunks; `header_carried` 1 chunk; `join_uncertain` 0; `rotated_source` 30 tables / 13 forms / 135 chunks, all on the 68-32 EOWR; `truncated_source_print` 7 of the 8 "records not printed" chunks of appx 30. Missed: `9 records not printed Mud Reports` (note and table title on one line); rule not loosened. Whether each linked table is the one the note refers to is UNKNOWN (not checked on the rendered page).

**A-C34 (design choice, test expectation).** `tests/test_corpus_sidecars_cli.py` asserts the exact set of sidecar files on the `k1` and standalone paths; both sets now include `provenance_caveats.jsonl` (exact comparison kept).

### Acceptance gates, cross-track test and held-out runs (WS2)

**A-C35 (design choice, acceptance criteria; PROPOSED).** [`ACCEPTANCE_CRITERIA.md`](ACCEPTANCE_CRITERIA.md) with gates (a) completeness, (b) table and numeric accuracy per stratum, (c) forms and generic fallback, (d) provenance in the K1 frame, (e1) to (e4) uncertainty routing, a VPI UAT checklist and the manual step for the preserved held-out PDFs. 31 gate ids with thresholds in `configs/benchmarks/track_a_gates_v1.json` (`track_a_gates/1`); `tests/test_track_a_acceptance_gates.py` keeps document and JSON in step. Blocking accuracy gates are "no regression" against the WS1 baseline report; the only absolute anchor (A-D03, 85.1%) is advisory and not comparable; `docs/reports/track-a-validation.md` (1,011/1,052 cells) is listed as a separate baseline. Gates (e1) and (e2) are consistency checks and say so.

**A-F44 (finding, gates on demo-v2, DEV data, silver gold).** Evaluator with `--qa-ledger data/interim/qa/demo-v2/qa-ledger.json --sidecars data/interim/qa/demo-v2 --gates configs/benchmarks/track_a_gates_v1.json`, exit 0, 12.6 s. Measured: a1 0, a2 0, a3 0 (the 5 empty pages are explained by the QA ledger; without it 5); every (b) gate at its baseline value; c1 33/33; c2 189/189; d1 1,474/1,474; d2 19,883/19,883; e1 `ocr_unverified` 190/190, `truncated_source_print` 7/7, `quality_review` 62/62 (sidecar verified); e2 MET only as vacuous (0 flagged pages). NOT MET: a4 (1 silent record-drop case, 54 rows: 68-32 p30-32) and the advisory e3 (5/190). NOT MEASURED: the e1 rotation part (not computed by evaluator v1) and e4 (0 human_verified cases). `eval_gold.gate_metrics` v1 does not export a4, c2 and the e1 rates, so the `--gates` table prints NOT MEASURED for them; their values were read from `report.json`.

**A-C36 (design choice, cross-track integration test).** `tests/test_k1_cross_track_integration.py` (18 tests, unittest, offline, 15 to 19 s; the fixture is built once per module run): a two-document corpus (a RIMBase-style daily report whose header page is positioned text reaching a verified `rimbase_template` form, and a blank EOWR) built through the real `k1` command with `configs/corpus/k1.json`; then the K1 v1 validator, Track B's compat logic and readers, Track C's `k1_store.compare` after a JSON round trip (`psycopg` stubbed only while importing; `read_chunks` skipped unless `PLATFORM_K1_DSN` is set), Track C's v0 checker (only its five known message classes allowed), lossless round trip of chunks/tables/forms/parents with boxes inside their pages, sidecar binding and completeness, no cost value in sidecar strings, tamper and wrong-release rejection, k1-path vs standalone byte equality, an interrupted write leaving no manifest, and the evaluator using a verified sidecar set and ignoring a tampered one. A real-release class runs the validator and the sidecar consumer check on demo-v2 or `TRACK_A_K1_RELEASE`; compat check (2) and the 161-event count of check (6) are demo-v2 facts, so they run only on `data/interim/k1/demo-v2` (another release runs check (6) only with `TRACK_A_K1_EXPECT_EVENTS`). Result: OK (1 skipped: `PLATFORM_K1_DSN` not set, live store read not attempted); pytest 17 passed, 1 skipped; with PyMuPDF blocked, OK (1 skipped).

<a id="a-f45"></a>

**A-F45 (finding, RBAC held-out run).** Rules sha256 equal to the freeze (A-D12). `rbac-holdout-v1` (AK-3 appx 02, 03, 24, 25, 31; 5 files, 17 pages, 116 chunks, 13 tables, 0 forms) built in 203 s; standalone sidecars 239 security rows. Against the expectations written before the run: appx 03 `wellafeactualrpt` confidential through the `Well Total` column (true positive); appx 31 `bhasummaryrpt` has no cost text and stays operational (true negative); **three false negatives**: appx 02 `costvsdepthrpt` (a cost chart, only an axis label `Cost $ (x1,000)`), appx 25 `wellsummaryrpt` (`Daily Costs $: 29,013 Well Costs $: 747,179` printed every report day; in K1 the value sits in the next cell and the plural label is not matched; 0 of 11 tables confidential) and, likely, appx 24 `wellinfojobrpt` (`Drill Cost:` with its amount on another line). 0 false positives. Checked against the PDF text layer by one non-expert reader (INSPECTED); pages not rendered. The classifier under-restricts this report family; rules not changed (a change would turn these files into design data).

<a id="a-f46"></a>

**A-F46 (finding, local evaluation release not built).** `scripts/build_track_a_eval_release.py --gold configs/benchmarks/track_a_gold_v1.json --raw data/raw --models data/interim/ocr_models` (AK-3 appendices 01, 32, 33, 36, 37, 44, the 78-32 EOWR and the 16A78-32 drilling summary; 253 pages) converted 0 of 8 documents in 91 minutes (the 96-page 78-32 EOWR still running) and was stopped. The `local_not_in_demo` group (13 cases) stays NOT EVALUATED.

**Historical finding, full test suite after the six workstreams (originally A-F47).** `python -m unittest discover -s tests -v` (docling interpreter, `PYTHONPATH=src`): `Ran 1994 tests in 503.518s`, `FAILED (failures=3, errors=9, skipped=131)` (second run, after the review fixes to the cross-track test; the first gave `Ran 1993`, the same failures and skips), against `Ran 1718`, `failures=3, errors=9, skipped=130` at HEAD `f2d7097`. The 12 failing ids are the same as at HEAD (rotated-table spans in `test_complex_grids` x3 and `test_source_grids`, `test_corpus_daily_log`, two `test_corpus_form_recognition` fixtures, `neo4j` / `psycopg` imports of `test_platform_loaders` / `test_platform_runner`, the root-README phrase of `test_contracts`, `test_native_numeric_cells`, `test_well_completion`); their causes were not investigated. The one extra skip is the live-store test of A-C36. The 14 new test modules: 274 passed, 1 skipped under pytest (first run; the cross-track module alone now gives 17 passed, 1 skipped).

**A-D15 (decision record: provisional owner decisions and deviations).** Provisional, for the owner to confirm or reverse: R3-6 (AI-assisted or reviewer-unnamed annotation sets are `silver_reference`), R3-1 point 4 (printed zero escalates, A-D11), Q4 and Q8 (enforcement and content typing opt-in, A-D13). Gate interpretation: "platform/validate_k1.py 0 errors" cannot hold for any K1 v1 package, because `platform/validate_k1.py` checks the K1 version 0 chunk schema (it fails all 1,474 rows at HEAD `f2d7097`, before any change); the release gate used is the K1 v1 package validator (`k1_validate`, 0 errors), and the v0 output is reported as is. Pointing `platform/validate_k1.py` at the v1 validator is a Track C decision. The baseline counts are the measured 1,474 / 288 / 127 / 1,168, not A-D10's numbers.

### Final engineering and local non-demo evaluation

<a id="a-f47"></a>

**A-F47 (finding, progressive ablation).** The cached Docling Fast export sequence C0 through C4 raised exact numeric cells from 178/401 to 280/401 and exact form pairs from 0/206 to 206/206 against silver references. C4 reproduced frozen demo-v2 with all 17/17 files byte-identical. [Evidence snapshot](../../../configs/benchmarks/track_a_evidence_summary_v1.json).

<a id="a-f48"></a>

**A-F48 (finding, PDFium-only export).** With imports of `fitz` and `pymupdf` blocked, the cached K1 export retained 280/401 exact numeric cells and 206/206 exact form pairs against silver references. Correct joins declined from 14/14 to 13/14, and the table count rose from 288 to 324. The run reused existing native conversions. [Evidence snapshot](../../../configs/benchmarks/track_a_evidence_summary_v1.json).

<a id="a-f49"></a>

**A-F49 (finding, demo candidate and source-grid caveat).** On silver references, demo-v3 reached 401/401 exact numeric cells and 12/12 exact AFE keyed cells, with 0/101 measured multipage activity rows dropped and `a4-gold-silent-record-drop` MET. The baseline had 1 silent case covering 54 absent rows. Adding `unclaimed_source_grid` to the guarded baseline surfaced the missing table while the rows remained absent. [Evidence snapshot](../../../configs/benchmarks/track_a_evidence_summary_v1.json).

<a id="a-f50"></a>

**A-F50 (finding, blind local non-demo comparison).** Incremental conversion completed 8/8 PDFs (253 pages) with no errors or timeouts at a 1,500-second per-document deadline. The 96-page EOWR ran last and finished in 283.457 seconds. Both exports validated and rebuilt 253/253 pages. The six K1 record files were byte-identical across the local profiles. Each scored 3 passes, 2 partials and 3 failures against silver references. The directional survey had 37/37 numeric cells exact, 7/10 headers exact and 2/17 dropped rows. Both profiles had 4 silent record-drop cases covering 58 rows and 3 unexplained empty pages. Five external permit scans remained `not_in_raw`. Standalone cross-reader calibration on the candidate was κ = 0.3333, precision 2/2 and recall 2/5. This was a blind profile comparison outside the demo, with existing cases tagged `design_set`. [Evidence snapshot](../../../configs/benchmarks/track_a_evidence_summary_v1.json).

<a id="a-f51"></a>

**A-F51 (finding, judge calibration and scale scenario).** Against silver references, `cross_reader` achieved ? = 1.0000 with 3/3 precision and recall on 13 numeric and form cases, with 20 abstentions. `qa_sidecar` achieved ? = 0.0571 on 33 cases. The 100,000-PDF cascade scenario estimated 94.6% less human review time, using assumed visual judge throughput and escalation rates. Human Gold and rented GPU results remain NOT EVALUATED. [Evidence snapshot](../../../configs/benchmarks/track_a_evidence_summary_v1.json).

<a id="a-f52"></a>

**A-F52 (8 December 2026, human gold refresh).** Track A owner Tran Quang Khai verified 42 local cases blind against upright source PDF renders and approved two corrections. `pg-ak3-appx-27-p1` rose from 73/80 to 82/90 in C0–C3 and from 74/80 to 83/90 in C4, both demo profiles and the PDFium-only export. Aggregate demo phrase recall shifted from 88/97 to 97/107, below the existing `b-page-text-recall` threshold. `dg-akutan-bit-summary` stayed at 3/118 numeric cells exact, 0/26 headers exact and 8/9 rows dropped in `v2`, `v3` and `combined_v3`. Demo-v3 calibration against human gold measured `cross_reader` at κ = 0.6286 (n = 13, 20 abstentions, precision 1/2, recall 1/1) and `qa_sidecar` at κ = 0.1149 (n = 33, precision 1/3, recall 1/6). [Human review record](HUMAN_GOLD_REVIEW.md) · [Evidence snapshot](../../../configs/benchmarks/track_a_evidence_summary_v1.json)

<a id="a-f53"></a>

**A-F53 (8 December 2026, cross-track enterprise benchmarks).** The 45-query RBAC replay returned no sidecar-forbidden chunks. An independent check still found financial exposures for both unprivileged roles. The guarded replay reduced measured exposure to zero. Both releases rebuilt 302/302 pages from PostgreSQL and verified 161 events, 28 NPT events and 206 mapped facts in Neo4j. BM25 recall stayed at 5/20. The recorded audit resolved 1,116/1,132 citations and grounded 229/291 numeric claims. The operations run isolated all four fault classes and completed 20,881 reads across five release switches with zero failed or partial reads. The stores finished on `demo-v2`. [Benchmark report](CROSS_TRACK_ENTERPRISE_BENCHMARKS.md) · [Evidence snapshot](../../../configs/benchmarks/track_a_cross_track_summary_v1.json)

<a id="a-f54"></a>

**A-F54 (12 December 2026, demo-v3 architecture evidence and follow-up).** The CPU replay isolated enabled recoveries, compared both TableFormer modes and the PDFium-only fallback, and traced local non-demo failures. The real-page follow-up measured four OCR engines on 12 pages (17 images per engine): RapidOCR preserved 59/63 native hybrid numeric tokens and 169/169 reviewed grid tokens, with scan scale Jaccard 0.9701. On eight local PDFs, all three switch removals retained 58/393 numeric exact and 58/111 row drops: borderless stayed silent, ruled panels abstained once, and form blocks added 33 blank entries plus one duplicate nonblank entry to 16 existing forms. Expanded Track B replay exposed daily date-routing regression from 26/27 to 18/27; a measurement-only K1 metadata router restored 26/27 and held-out 22/23. Event strict answers rose from 18/58 to 55/58; three frozen-plan errors remained. Cross-report BM25 stayed 5/9 and per-well retrieval 6/9. No production extraction, profile, gold or threshold changed; no sealed sources, GPU or paid API were used. Seven follow-up tables, evidence links, source hashes, script compilation and the 12 requested tests are checked by the verification receipt. [Architecture evidence and defense](ARCHITECTURE_EVIDENCE_AND_DEFENSE.md) · [E63](../../experiments/E63-track-a-architecture-defense.md) · [Verification](../../../data/interim/eval/defense-v1/verification.json)

<a id="a-f55"></a>

**A-F55 (13 December 2026, Chặng 2 root-cause closures, PDFium-only parity, and evaluator gate completion).** Follow-up engineering on the gaps surfaced in `E63` without modifying frozen profiles, gold references, or sealed datasets:
1. **Cross-track Track B handover note (`DateRouter`).** Documented the `context.report_date` drop in `graphrag/data.py` and colonless `Report For\s+` regex miss in `graphrag/retrieval.py` (`18/27` vs `26/27` `hit@5`) in [`docs/tracks/B-graphrag/note-from-track-A-2026-12-13.md`](../B-graphrag/note-from-track-A-2026-12-13.md) (pushed in `6c617e7` per cross-track rule `B-F65`).
2. **Physical empty-column continuation alignment (`table_join.align_empty_ruled_columns`).** When a headerless continuation table has fewer columns (`2 <= b["num_cols"] < a["num_cols"]`), `plan_joins` checks whether both pages print matching vertical dividers (`ruled_vertical_edges` within `3.5 pt` for all `a["num_cols"] + 1` edges), every text-layer word in `b` falls strictly inside one physical column without crossing dividers, and the populated physical columns match `b["grid"]` token-for-token. Dual-reader `demo-v3` remains **17/17 files byte-identical** to `data/interim/ablation/demo-v3`. On `local-v3` (`8` PDFs, `253` pages), `an-akutan-liner-components` (`gdr882_ak3_appx_36_8_casinginforpt_160920160154.pdf` pages 1–2, `35×9` + `8×8` -> `43×9`) moves from `0/210` exact numeric cells and `42/42` dropped rows (`FAIL`) to **`210/210` exact numeric cells and `0/42` dropped rows (`PASS`)**, lifting `local_not_in_demo` exact numeric cells from `58/393` (`14.76%`) to **`268/393` (`68.19%`)** and reducing dropped rows from `58/111` to **`16/111`** (`4 PASS / 2 PARTIAL / 2 FAIL`).
3. **Zero-AGPL `pypdfium2`-only connected ruled components (`source_grids._pdfium_ruled_components`).** When `pymupdf` is absent, PDFium rulings are decomposed into connected stroked table components (clustering double-line borders at `3.5 pt`, ignoring inner cell-shading `rects` inside stroked tables, and reconstructing `row_span`/`col_span` merged header rectangles tagged `complex_grid`). In a clean-room child process blocking `fitz` and `pymupdf`, `demo-v3` achieves **100% parity with dual-reader `demo-v3` on every gold metric**: `401/401` exact numeric cells, `12/12` AFE keyed cells, `206/206` exact form pairs, `0/101` multipage row drops, **`14/14` correct table joins** (recovering `jn-eowr-56-32-p25-26`), `97/107` official phrase recall, and `286` exported tables (eliminating the `+38` spurious header-block tables).
4. **Evaluator gate completion & multi-release QA/sidecars (`eval_gold`, `evaluate_track_a_ingestion.py`, `run_local_holdout_eval.py`).** Wired `agg.<group>.<stratum>.kv_exact_f1` (`c2-forms-kv-exact`) and `uncertainty.e1.{ocr_unverified,truncated_source_print,quality_review,rotated_source}` (computing per-record `rotated_source` across `table`, `form` and `chunk` records via PDFium `upright_turn` when `inputs.pdf_signals == "evaluated"` and `--raw` resolves all files) into `gate_metrics`, moving `demo-v3` `--gates` from `22 MET / 3 NOT MET / 6 NOT MEASURED` to **`27 MET / 3 NOT MET / 1 NOT MEASURED`** (only vacuous `e2-review-on-flagged-pages` with 0 flagged pages). Added diagnostic `recall_with_sections` (`102/107`, `0.9533`, vs unchanged official `97/107`, `0.9065`) and repeated `--qa-ledger` / `--sidecars` matching per release, reducing `local-v3` `silent_empty_pages` from `3` to **`0`** (`FORGE 16A(78)-32` `document_index` pages 2–4 explained by `PAGE_EMPTY_EXPLAINED_BY_EXCLUSION`).
5. **Plan `R8` links & unit tests.** Replaced the 6 broken relative links to git-ignored preserved benchmark manifests in `docs/` (`0` broken links across `docs/**/*.md`), added preserved-benchmark default fallbacks to the 4 benchmark helper scripts, updated stale §7.5 Track A items in `docs/DEVELOPMENT_PLAN.md`, and added `tests/test_track_a_chang2.py` (`5` tests).
