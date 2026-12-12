# Track A architecture evidence and defense

This study replays the frozen Track A pipeline on cached conversions and local PDFs. The demo release is development evidence. The local non-demo PDFs were held out of demo construction and come from the same local collection. The curated cases measure specific layouts and failure modes rather than population-level accuracy. The gold manifest marks each case as `human_verified` or `silver_reference` and excludes tagged duplicate pages from the score. [Gold manifest](../../../configs/benchmarks/track_a_gold_v1.json) · [Human review record](HUMAN_GOLD_REVIEW.md)

## How a PDF becomes a K1 package

```mermaid
flowchart LR
    A[PDF and source digest] --> B[Page analysis and reader coordinates]
    B --> C[Docling layout and TableFormer]
    B --> D[OCR routing]
    D --> C
    C --> E[Cached Docling items and corpus chunks]
    E --> F[Source geometry and table continuation]
    E --> G[Forms and report identity]
    F --> H[K1 chunk text, rows and provenance]
    G --> H
    H --> I[Schema and reference validation]
    H --> J[QA and provenance sidecars]
    I --> K[Track B readers, retrieval and events]
```

| Stage | Files and controls | Engineering rationale |
|---|---|---|
| PDF custody and coordinates | [Catalog](../../../src/graph_builder/corpus/catalog.py), [page analysis](../../../src/graph_builder/corpus/analysis.py), [PDFium words and rulings](../../../src/graph_builder/corpus/text_layer.py), [orientation](../../../src/graph_builder/corpus/orientation.py). Corpus `analysis`, optional `analysis.page_orientation` | Source hashes bind the conversion and the package to the same PDF. Native glyphs and path coordinates support evidence boxes, orientation checks and rerunnable geometry. |
| Layout and table structure | [Corpus converter](../../../src/graph_builder/corpus/convert.py), [segmentation and cache](../../../src/graph_builder/corpus/process.py), [exploration converter](../../../src/graph_builder/ingestion/convert.py). Corpus `table_mode`, `segment_pages` | Docling exposes layout items, bounding boxes, cell spans and a consistent document representation. TableFormer Fast and Accurate share this interface and use cell matching. The cache lets K1 variants reuse identical conversion bytes without incurring model inference again. |
| OCR | [Routing](../../../src/graph_builder/corpus/analysis.py), [engine settings](../../../src/graph_builder/corpus/ocr_engines.py), [converter](../../../src/graph_builder/corpus/convert.py). Corpus `ocr.engine`, `ocr.model_size`, `analysis` | Page analysis selects text, hybrid or full-page OCR. Native text is retained where it is usable. Small RapidOCR is the existing English default. Earlier engine experiments and their narrower scope are in the [selection rationale](SELECTION_RATIONALE_AND_LICENSES.md). |
| Corpus chunk preparation | [Corpus chunker](../../../src/graph_builder/corpus/chunking.py), [repeated-line detection](../../../src/graph_builder/ingestion/filters.py), [table serialization](../../../src/graph_builder/ingestion/tables.py). `filters`, `chunking.max_chars`, `chunking.strategy`, optional `chunking.table_markdown` | The parser's items are filtered and packed into passages and row-bounded Markdown. Each chunk retains source spans. Repeated furniture removal and the separate treatment of heading text affect page phrase recall. |
| Evidence-based recovery | [K1 build](../../../src/graph_builder/corpus/k1_build.py), [source grids](../../../src/graph_builder/corpus/source_grids.py), [complex grids](../../../src/graph_builder/corpus/complex_grids.py), [aligned grids](../../../src/graph_builder/corpus/aligned_grids.py). `recover_source_grids`, `recover_complex_grids`, `recover_borderless_grids` | The source PDF provides candidate rulings, glyph inventory, cell ownership and rotation evidence independent of the cached parser grid. Some candidates require agreement between PDF readers. Missing or disputed evidence leads to abstention. |
| Table layouts and continuation | [Operations summary](../../../src/graph_builder/corpus/ops_tables.py), [casing](../../../src/graph_builder/corpus/casing_tables.py), [ruled panels](../../../src/graph_builder/corpus/ruled_panels.py), [financial grid](../../../src/graph_builder/corpus/financial_grids.py), [upright activity](../../../src/graph_builder/corpus/activity_detail.py), [split rows](../../../src/graph_builder/corpus/split_rows.py), [joins](../../../src/graph_builder/corpus/table_join.py). `table_rules`, `financial_summary_recovery`, `upright_activity_recovery`, `table_join` | Targeted layout checks recover rows, cells and page continuations where the source supplies sufficient evidence. Geometry, repeated header evidence and numeric series checks control joining. Grid and row provenance survive the join. |
| Forms | [Forms](../../../src/graph_builder/corpus/forms.py), [form blocks](../../../src/graph_builder/corpus/form_blocks.py), [RIMBase template](../../../configs/corpus/rimbase_form_template.json). `forms`, `form_blocks` | Template label and value positions support exact field pairing. Form blocks supply separate evidence for grouped labels, multiline values and blocks outside the basic template. |
| Context and final chunking | [Report context](../../../src/graph_builder/corpus/report_context.py), [section context](../../../src/graph_builder/corpus/section_context.py), [K1 record builder](../../../src/graph_builder/corpus/k1_build.py). `report_context`, `section_context` | Dates and well IDs travel with daily chunks for downstream events. Section hierarchy helps consumers navigate passages. K1 publishes separate table, form, chunk and parent records with stable references. |
| Provenance, validation and QA | [K1 export](../../../src/graph_builder/corpus/k1_export.py), [validator](../../../src/graph_builder/corpus/k1_validate.py), [provenance caveats](../../../src/graph_builder/corpus/provenance_caveats.py), [quality ledger guide](../../components/quality-ledger.md). `manifest.pdf_readers`, `quality`, QA ledger and sidecar binding | Digests, page and bounding-box fields allow consumers to inspect evidence. Structural validation, provenance caveats and QA monitor different properties. The case-level diagnostics below measure how much defect information the signals carry. |

The controlled K1 experiments start from the [demo-v3 profile](../../../configs/corpus/candidates/k1_demo_v3.json). The replay evaluates the K1 components and parser mode, with follow-up measurements of local OCR engines and additional Track B question sets. Earlier alternative selection and license evidence are documented in the [selection rationale](SELECTION_RATIONALE_AND_LICENSES.md).

## Reproduce the measurements

Run from the repository root in PowerShell. Conversion uses the pinned local artifacts and the cached OCR weights. The layout and Accurate weight hashes are recorded in [the model receipt](../../../data/interim/eval/defense-v1/model_assets.json). The expected artifact directory layout follows [model provenance](../../components/model-provenance.md).

```powershell
$env:PYTHONPATH = 'src'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$env:OMP_NUM_THREADS = '2'
$env:MKL_NUM_THREADS = '2'
$env:OPENBLAS_NUM_THREADS = '2'
$trackAPython = 'explorations/ingestion/.venvs/docling/Scripts/python.exe'
& $trackAPython scripts/run_track_a_component_ablation.py --cold-anchors --resume
& $trackAPython scripts/run_track_a_component_ablation.py --resume --reuse-reader-layout
& $trackAPython scripts/run_track_a_parser_comparison.py
& $trackAPython scripts/run_track_a_parser_comparison.py --k1-timing-only
& $trackAPython scripts/run_track_a_reader_comparison.py
& $trackAPython scripts/run_track_a_sensitivity.py --resume --reuse-reader-layout
& $trackAPython scripts/run_track_a_forensics.py
& $trackAPython scripts/run_track_a_downstream.py
& $trackAPython scripts/run_track_a_ocr_audit.py
& $trackAPython scripts/run_track_a_component_ablation.py --corpus local --resume
& $trackAPython scripts/run_track_a_downstream.py --expanded-only
& $trackAPython scripts/verify_track_a_defense.py
& $trackAPython -m unittest tests.test_options_default_off tests.test_track_a_acceptance_gates
```

The raw evidence paths resolve in a workspace with `data/interim/eval/defense-v1` populated. K1 profiles, gold and gate files are read from their existing paths. The reports include the evaluator command, source coverage, validation status and release digests. Blocked gates are recorded alongside extraction results. [Evaluator](../../../scripts/evaluate_track_a_ingestion.py) · [Frozen gates](../../../configs/benchmarks/track_a_gates_v1.json)

## 1. Which demo-v3 components carry the score?

The full export reproduced all 17 files byte for byte. The table reports absolute full-profile counts and deltas for each removal. A positive row-drop delta means the variant lost more rows. Gold denominators are counted `human_verified` cases on `demo_release`. The numeric column counts table-grid cells and the keyed column scores the separate cost cells. Each export passed K1 structural validation. [Release comparison](../../../data/interim/eval/defense-v1/components/baseline_comparison.json) · [Validation, gates, case metrics and Track B logs](../../../data/interim/eval/defense-v1/components/summary.md) · [Delta values](../../../data/interim/eval/defense-v1/components/summary.json)

Effects are marginal at the full profile. `recover_source_grids` is the outer gate for complex and borderless recovery, so its loss of the 56-32 join overlaps with the loss when complex recovery alone is removed. Both runs left one side at nine columns while the other had ten. [Full join decision](../../../data/interim/eval/defense-v1/components/full/export.json) · [Complex-grids-off decision](../../../data/interim/eval/defense-v1/components/no_complex_grids/export.json)

| Component removed | Numeric /401 | Keyed /12 | Rows dropped /101 | Joins /14 | Form pairs /206 | Phrases /107 | Tables | Chunks | Forms | Events | Export s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Full profile | 401 | 12 | 0 | 14 | 206 | 97 | 289 | 1,470 | 127 | 161 | 62.91 |
| Source grids | 0 | 0 | 0 | −1 | 0 | 0 | −2 | −3 | 0 | 0 | −44.04 |
| Complex grids | 0 | 0 | 0 | −1 | 0 | 0 | −2 | −3 | 0 | 0 | −32.24 |
| Borderless grids | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | −16.83 |
| Operations Summary | 0 | 0 | 0 | 0 | 0 | 0 | −4 | −2 | 0 | 0 | −12.17 |
| Casing | −18 | 0 | 0 | 0 | 0 | 0 | −7 | −7 | 0 | 0 | −14.45 |
| Ruled panels | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | −16.23 |
| Table joining | −84 | 0 | +28 | −14 | 0 | 0 | +14 | 0 | 0 | 0 | −18.97 |
| Financial summary | 0 | −12 | 0 | 0 | 0 | 0 | −3 | −3 | 0 | 0 | −16.54 |
| Upright activity | −121 | 0 | +54 | 0 | 0 | 0 | +2 | +7 | 0 | 0 | −16.46 |
| Form template | 0 | 0 | 0 | 0 | −206 | −1 | 0 | −64 | −64 | 0 | −19.30 |
| Form blocks | 0 | 0 | 0 | 0 | 0 | 0 | 0 | −33 | −33 | 0 | −15.29 |
| Section context | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | −17.13 |
| Report context | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | −133 | −15.49 |

- **Load-bearing on the measured cases.** Upright activity and table join recover different missing rows. Casing carries rotated-grid accuracy, and the financial summary carries the keyed cost checks. The form template carries all scored exact form pairs even when form blocks can still emit records. Report context supplies the date evidence the event builder requires. [Ablation records](../../../data/interim/eval/defense-v1/components/summary.json)
- **Effects outside the headline scores.** Form blocks add 33 form records beyond the support of the scored gold pairs. The Operations Summary rule writes 81 table parts and raises the net table count by four. When that rule is gone, the NPT appendix supplies one event that the daily tables lose. Borderless recovery and ruled panels left the page, table, form, chunk and parent files byte-identical. Section context changed chunk and parent files with all displayed counts invariant. [Record hashes and affected cases](../../../data/interim/eval/defense-v1/components/side_effects.json) · [Operations Summary intervention](../../../data/interim/eval/defense-v1/components/no_ops_summary/run.json)
- **Export cost.** The table uses one sequential run per variant with a fixed thread budget and previously computed PyMuPDF page-layout predictions. All other K1 work ran during each timed export. The separate cold full, source-grids-off and complex-grids-off exports took 193.03 s, 31.63 s and 131.22 s, respectively. Both timing paths identify source-grid recovery as a material cost. Single-run timing cannot distinguish the smaller effects from run-to-run variance. [Cold full](../../../data/interim/eval/defense-v1/components/full/cold_run.json) · [Cold without source grids](../../../data/interim/eval/defense-v1/components/no_source_grids/cold_run.json) · [Cold without complex grids](../../../data/interim/eval/defense-v1/components/no_complex_grids/cold_run.json)

## 2. Fast, Accurate and the effect of K1 rules

The historical parser exploration reported 85.1% mean data-cell accuracy for Fast and 68.9% for Accurate. The replay uses the current human gold and exact numeric, dimensional, header and row-drop checks. The raw arms apply the C0 configuration, which retains K1 packaging and uses a disabled form template. The Accurate arm changes the corpus `table_mode` while preserving the source bytes, page analysis, OCR, cell matching and chunking settings. Fast plus rules uses the full demo-v3 profile on each source group. [Historical selection rationale](SELECTION_RATIONALE_AND_LICENSES.md) · [Corpus mode selection](../../../src/graph_builder/corpus/convert.py) · [Cached stage definitions](../../../configs/benchmarks/track_a_ablation_v1.json)

The paired denominators include cases with missing predicted tables. A tagged duplicate stays in the case report and is excluded from the paired score. The scope is determined from the gold source manifest. Historical Fast processing receipts reflect the cache state when recorded. Accurate wall time comes from a fresh CPU worker per PDF and includes analysis, conversion, chunking and validation. Peak memory is the worker's Windows peak working set. K1 export time is reported separately in the component ablation. [Parser experiment](../../../scripts/run_track_a_parser_comparison.py)

| Source group | Counted / human cases | Profile | Numeric exact | Dimensions exact | Headers exact | Rows dropped | Keyed exact | Conversion s/page |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| `demo_release` | 33/34 | Raw Fast | 178/401 | 3/7 | 16/44 | 86/144 | 0/12 | 1.931 (historical) |
| `demo_release` | 33/34 | Raw Accurate | 18/401 | 3/7 | 7/44 | 105/144 | 0/12 | 3.330 (fresh) |
| `demo_release` | 33/34 | Fast + rules | 401/401 | 6/7 | 39/44 | 0/144 | 12/12 | Same Fast cache |
| `local_not_in_demo` | 8/8 | Raw Fast | 48/393 | 3/7 | 19/61 | 63/111 | — | 2.961 (historical) |
| `local_not_in_demo` | 8/8 | Raw Accurate | 21/393 | 3/7 | 11/61 | 53/111 | — | 3.434 (fresh) |
| `local_not_in_demo` | 8/8 | Fast + rules | 58/393 | 4/7 | 22/61 | 58/111 | — | Same Fast cache |

The manifest contains 42 human-verified and 364 silver-reference cases. The 16 fresh conversions covered 302 demo and 253 local non-demo pages. Peak worker memory was 2.959 GiB on the demo documents and 2.965 GiB on the local non-demo documents. The Fast and Accurate timing columns describe different execution conditions. The quality comparison shares case references and source bytes. [Per-document times, memory, cases and verification counts](../../../data/interim/eval/defense-v1/parser/summary.json) · [Parser inputs](../../../data/interim/eval/defense-v1/parser/inputs.json)

The cold K1 rules layer on cached conversions took 193.03 s on the demo (0.639 s/page) and 258.53 s on local non-demo (1.022 s/page). The timed local export reproduced the frozen release's records and K1 manifest. The archived package also carries an evaluation build receipt and its checksum entry. [K1 layer timings and package comparison](../../../data/interim/eval/defense-v1/parser/k1_timing.json)

- On the demo directional survey, Accurate returned nine columns where Fast returned ten, with the same region overlap. The positional numeric score fell from 169/169 to 9/169. Both raw modes lacked a qualifying NPT continuation and the 68-32 activity table, which the Fast + rules run scored at 84/84 and 121/121. [Raw Accurate](../../../data/interim/eval/defense-v1/parser/raw_accurate/evaluation.json) · [Raw Fast](../../../data/interim/eval/defense-v1/parser/raw_fast/evaluation.json) · [Fast + rules](../../../data/interim/eval/defense-v1/parser/fast_plus_rules/evaluation.json)
- On the holdout bit summary, Accurate raised exact numeric matches from 3/118 to 7/118 and reduced dropped rows from 8/9 to 1/9, with 0/26 header labels exact in both modes. On mud, Accurate reduced dropped rows from 6/24 to 2/24 with 0/3 numerics exact. The directional survey fell from 37/37 to 6/37. The liner and cement numeric failures persisted. [Paired case results](../../../data/interim/eval/defense-v1/parser/summary.json)
- Fast + rules has the strongest exact numeric and header results among these profiles in both source groups. Accurate's lower holdout row-drop count shows a different trade-off, especially where the parser can retain a row while assigning its values to the wrong columns. The holdout results leave substantial room for improving structural fidelity without changing the global parser default. [Matched case metrics](../../../data/interim/eval/defense-v1/parser/summary.json)

## 3. What changes with PDFium alone?

The clean-room worker starts with both `fitz` and `pymupdf` blocked and verifies the imports fail. It re-exports the same Fast conversion cache and demo-v3 configuration. This isolates the optional AGPL-3.0 dependency during K1 construction. The manifest records the available reader versions for the selected recovery paths, which makes the reader change visible in the package identity. [Reader experiment](../../../scripts/run_track_a_reader_comparison.py) · [Reader manifest logic](../../../src/graph_builder/corpus/k1_export.py) · [Licenses](SELECTION_RATIONALE_AND_LICENSES.md)

The dual-reader path proposes grids using PyMuPDF rulings and layout. For an ordinary source grid, `independently_proven` checks the complete cell words and empty cells against both readers. Complex and rendered grids have their own source checks. The fallback `pdfium_panels` clusters horizontal and vertical PDFium vector rulings into coordinates, builds cells and reads words from that same layer. The ordinary two-reader check is bypassed because its PyMuPDF page is absent. These changes can affect both the candidate inventory and cell boundaries. Ruled-panel repair and split-row repair also have reader-dependent branches. [Source grids](../../../src/graph_builder/corpus/source_grids.py) · [Complex grids](../../../src/graph_builder/corpus/complex_grids.py) · [Ruled panels](../../../src/graph_builder/corpus/ruled_panels.py) · [Split rows](../../../src/graph_builder/corpus/split_rows.py)

Table joining still uses PDFium for page-body and header evidence. Its input grid dimensions and positions come from the earlier recovery stages. It examines the last eligible table on one page and the first on the next, so a new or differently partitioned grid can change what the join evaluates. [Join candidate selection and blocking checks](../../../src/graph_builder/corpus/table_join.py)

| Measure | Dual reader | PDFium only | Delta |
|---|---:|---:|---:|
| Exact numeric cells | 401/401 | 401/401 | 0 |
| Exact keyed cells | 12/12 | 12/12 | 0 |
| Correct joins | 14/14 | 13/14 | −1 |
| Exact form pairs | 206/206 | 206/206 | 0 |
| Multipage rows dropped | 0/101 | 0/101 | 0 |
| Page phrases | 97/107 | 97/107 | 0 |
| Tables | 289 | 325 | +36 |
| Chunks | 1,470 | 1,506 | +36 |
| Forms | 127 | 127 | 0 |

PDFium-only recovery added 38 ordinary source grids. The dual-reader variant recorded three complex grid additions and nine repartitions. The increase of 36 logical tables is accounted for by 38 ordinary additions, three fewer complex additions and one fewer join. The archived demo-v2 manifests show the same 288-to-324 table change and the same recovery counts. Determining whether each extra grid is desirable requires an independent label for that grid. [Reader evidence and archived manifests](../../../data/interim/eval/defense-v1/readers/summary.json)

For `jn-eowr-56-32-p25-26`, the dual-reader path repartitioned the page 25 and 26 fragments into ten-column grids. Both page-body tests and x-alignment passed, with repeated source headers and continuing numeric series. PDFium-only left Docling's nine-column page 26 fragment. The same boundary and x-alignment tests still passed. The rejection was `column_count_differs`. The p22–p25 join survived. The standalone FORGE directional survey also lost one exact header label, from 10/10 to 9/10, while retaining the numeric result. [Join decisions, regions and cells](../../../data/interim/eval/defense-v1/readers/summary.json)

## 4. Which geometry thresholds have room to move?

The sweep varies one setting at a time about the registered value. It compares the case scores and the serialized table, form and chunk files. The thresholds exercise different physical signals. The bottom-gap fraction limits whitespace below the last table after page furniture is excluded. Header x tolerance compares the horizontal positions of corresponding header text. Series length controls the evidence from repeated or monotonic rows. Operations Summary overlap gates assignment of the source row band to a cached table. The form phrase gap scales the word-to-word distance by local text height before accepting a value as one phrase. [Sweep runner](../../../scripts/run_track_a_sensitivity.py) · [Table join](../../../src/graph_builder/corpus/table_join.py) · [Operations Summary](../../../src/graph_builder/corpus/ops_tables.py) · [Form blocks](../../../src/graph_builder/corpus/form_blocks.py)

`band_tolerance_pt` belongs to gold construction. The experiment passes each setting to the release scorer and separately reruns the gold builder's source-word verification on the curated clips. The frozen manifest remains the scoring target throughout. [Gold builder](../../../scripts/build_track_a_gold.py) · [Evaluator configuration](../../../configs/benchmarks/track_a_eval_v1.json)

Every score in a row applies at each of the five settings listed. Bold indicates the registered value. The comparison covers 30 points. [All points, case differences and file hashes](../../../data/interim/eval/defense-v1/sensitivity/summary.json) · [Per-point table](../../../data/interim/eval/defense-v1/sensitivity/summary.md)

| Parameter | Settings | Joins | Numeric exact | Form pairs | Tables | Gold clips verified |
|---|---|---:|---:|---:|---:|---:|
| `bottom_gap_max_frac` | 0.06, 0.09, **0.12**, 0.16, 0.20 | 14/14 | 401/401 | 206/206 | 289 | — |
| `header_x_tolerance_rel` | 0.015, 0.02, **0.03**, 0.05, 0.08 | 14/14 | 401/401 | 206/206 | 289 | — |
| `series_min_rows` | 3, 4, **5**, 6, 8 | 14/14 | 401/401 | 206/206 | 289 | — |
| `docling_overlap` | 0.3, 0.4, **0.5**, 0.6, 0.7 | 14/14 | 401/401 | 206/206 | 289 | — |
| `value_phrase_gap_em` | 1.5, 2.0, **2.5**, 3.0, 4.0 | 14/14 | 401/401 | 206/206 | 289 | — |
| `band_tolerance_pt` | 1.0, 1.5, **2.0**, 3.0, 4.0 | 14/14 | 401/401 | 206/206 | 289 | 4/4 |

- The largest bottom gap among the accepted joins was 0.0516 of page height, within the tightest tested limit. Header alignment and the other join signals preserved the same output records across the horizontal tolerance range. With `series_min_rows=3`, one existing join gained a `series_continues` reason. Its header and ruling evidence already supported the continuation. This is metadata sensitivity on a score plateau. [Join diagnostics](../../../data/interim/eval/defense-v1/sensitivity/diagnostics.json)
- All overlap settings delivered 77 replacements and four additions. The span and token safeguards see the same counterpart inventory throughout this interval. The form, table and chunk files were byte-identical at every form-gap setting. The measured block values therefore stayed on the same side of the phrase-splitting decisions over this interval. All four curated gold clips passed source-word verification at every point and preserved their frozen values. [Operations Summary diagnostics](../../../data/interim/eval/defense-v1/sensitivity/diagnostics.json) · [Case-level sweep data](../../../data/interim/eval/defense-v1/sensitivity/summary.json)

These plateaus apply to the tested development documents and one-at-a-time changes. Layouts with wider type, different label spacing or shorter continuations can cross the same boundaries. [Sweep scope and coverage](../../../data/interim/eval/defense-v1/sensitivity/summary.md)

## 5. Where Track A fails

### Local PDFs outside the demo

The local replay evaluates eight human-verified cases across eight PDFs. The official grid score requires one table spanning every gold page, then filters candidates by first-page box overlap and ranks them by IoU. Numeric exactness within a matched table compares cell positions after each side's declared header rows. These choices matter when interpreting the misses. [Matching and scoring code](../../../src/graph_builder/corpus/eval_gold.py) · [Positional table scoring](../../../src/graph_builder/corpus/eval_metrics.py) · [Local source and record evidence](../../../data/interim/eval/defense-v1/forensics/local_evidence.json)

| Local case | Pages | Official result | Cause or retained evidence |
|---|---|---|---|
| `an-akutan-liner-components` | 1–2 | 0/210 numeric, 42/42 rows dropped by the evaluator | Docling found both fragments. K1 kept a 35×9 casing grid on page 1 and an 8×8 continuation on page 2. The first-page grid overlaps the gold region. The continuation has no ninth torque column and the join requires equal widths. No table covers both pages, so the official matcher returns `TABLE_NOT_FOUND`. |
| `dg-akutan-bit-summary` | 1 | 3/118 numeric, 0/26 headers, 8/9 rows dropped | The crop overlaps the gold box exactly. A dense, upright Bit Summary form became a 10×21 grid against an 11×26 reference. The native grid fuses header text and interleaves report furniture with data such as `4.835 ADT Field:`. K1 retains the native grid. This is a cell-ownership defect in a compound layout. |
| `dg-akutan-cement` | 1 | 0/7 numeric, 3/4 headers, 0/12 rows dropped | A matched 13×4 form grid contains the printed amounts, including `4.500`, `100` and `170`. The declared header count offsets the positional body comparison by a row. Supplying the reviewed header count in a diagnostic replay recovers 7/7 numeric cells. |
| `dg-akutan-mud` | 1 | 0/3 numeric, 6/24 rows dropped | The correct region becomes a 22×4 grid against a 24×4 reference. The saved rows contain `0`, `90.00` and `52` with their source labels. Diagnostic header alignment recovers 3/3 numeric cells, with 5/24 row keys still missing. |
| `dg-akutan-directional-survey` | 1 | 37/37 numeric, 7/10 headers, 2/17 rows dropped | The 19×10 region matches. The ruled-panel repair abstains (`unproven_ruled_panel`), leaving a structurally defective table even though its tested numeric cells are exact. |
| `dg-akutan-casing` | 1 | 8/8 numeric, 9/9 headers | The casing rule provides a matched 3×9 grid along with a separately retained native residual. |
| `an-forge16a-td-coordinates` | 7–8 | 10/10 numeric, 3/3 headers | The orphan header and its continuation become one 6×3 table. |
| `an-forge78-daily-header-2` | 30 | 45/45 exact form pairs | K1 retains the reviewed header values. |

The liner, bit, cement and mud target pages are upright in the source diagnostics. Liner requires continuation repair, the bit case needs better structure extraction, and the cement and mud numeric failures expose a header-alignment artifact in positional evaluation. The diagnostic uses the reviewed header count on copied score inputs and preserves the official scores above. [Page frames and matching boxes](../../../data/interim/eval/defense-v1/forensics/local_evidence.json) · [Header-alignment verification](../../../data/interim/eval/defense-v1/forensics/alignment_diagnostics.json)

The three unexplained empty pages are pages 2–4 of the FORGE 16A(78)-32 drilling summary, with 227, 251 and 238 PDFium words. Each page has one Docling item labelled `document_index` that the corpus chunker excludes. The pages remain in K1 with zero chunks. The standalone local evaluator reports three silent empties because the exclusion reason is missing from its explanation input. This is a traceability gap for deliberate index filtering. [Empty page source and Docling items](../../../data/interim/eval/defense-v1/forensics/local_evidence.json) · [Local gate report](../../../data/interim/eval/defense-v1/forensics/local/gates.json)

### Ten missed phrases and the blocking page-text gate

The full demo recovered 97/107 phrases (`0.9065`) against the registered `0.9072` threshold. The scorer searches chunk body text and form key/value strings. Section labels alone do not satisfy it. Removing the `section_context` option leaves phrase recall unchanged because the corpus chunker already routes headings into section state. [Demo gate report](../../../data/interim/eval/defense-v1/forensics/demo/gates.json) · [Phrase scoring and chunking](../../../src/graph_builder/corpus/eval_gold.py) · [Heading handling](../../../src/graph_builder/corpus/chunking.py) · [Ablation](../../../data/interim/eval/defense-v1/components/no_section_context/run.json)

| Source page | Missed phrase | Where it went |
|---|---|---|
| AK-3 Appendix 27 p1 | Daily Drilling Report Well ID: AK-3 | Printed in the upper-left title block. Docling combines it as a heading. The form keeps `Well ID: AK-3` and the chunk text omits the full title. |
| AK-3 Appendix 27 p1 | Operations Summary | The centered PDF heading survives `running_line`. It marks a section boundary, while K1 presents the operations rows. |
| AK-3 Appendix 27 p1 | Management Summary | A PDF and Docling heading. K1 carries it as `section` on the following management paragraph. |
| AK-3 Appendix 27 p1 | Comments | A centered standalone heading with no matching body text. It survives the running-line filter and fails the chunk-text check. |
| AK-3 Appendix 27 p1 | Safety Information | Printed in the strip after the inventory titles. Docling groups the titles in one heading, which K1 stores as section metadata above the safety fields. |
| AK-3 Appendix 27 p1 | Weather Information | A centered heading retained as the section label on the weather chunk. |
| AK-3 Appendix 27 p1 | Geothermal Resource Group | A repeated upper-margin heading removed by `running_line` before chunking. |
| AK-3 EOWR p2 | Executive Summary | Native heading retained as `section` on the first summary paragraph. |
| AK-3 EOWR p7 | Drilling Summary | Native heading retained as `section` on both drilling summary chunks. |
| FORGE 68-32 EOWR p18 | Report For 02-Mar-19 2 Report No: Sect: 26 Town: 26S Rng: 9W County: Beaver State: UT | The PDF prints the date and report number on a band below the location labels. Docling distributes those fields across a large table. K1 form fields preserve them individually in a different order, and neither representation supplies the scored contiguous phrase. |

All ten misses are on text-mode pages. The source evidence includes PDFium word boxes, alternate-reader blocks for split phrases, original and filtered Docling items, and the exact K1 chunks and form fields. [Phrase trace](../../../data/interim/eval/defense-v1/forensics/phrases.json) · [Alternate text blocks](../../../data/interim/eval/defense-v1/forensics/source_phrase_blocks.json)

### QA calibration and routing

The ledger judge evaluates WARNs on matched table IDs for table cases and page IDs for phrase and form cases. Its support is 33 counted demo cases, with eight holdout cases outside the ledger binding and one duplicate excluded from scoring. The `quality = review` triage measure uses the matched K1 records, plus any evaluated source-grid caveat routing. Its recall is 0/6 on demo and 0/11 across both local groups. This is the separate `e4-triage-human-recall` result. [Case-by-case adjudication and flags](../../../data/interim/eval/defense-v1/forensics/qa.json) · [Combined gate report](../../../data/interim/eval/defense-v1/forensics/combined/gates.json)

| Signal or case scope | TP | FP | FN | TN | Cohen's κ |
|---|---:|---:|---:|---:|---:|
| Any scoped QA WARN, demo | 1 | 2 | 5 | 25 | 0.1149 |
| `CHAR_RATIO_HIGH` | 1 | 1 | 5 | 26 | — |
| `TABLE_RECONSTRUCTION_ABSTAINED` | 0 | 1 | 6 | 26 | — |
| `OCR_PAGE_NO_REFERENCE` | 0 | 0 | 6 | 27 | — |
| `TABLE_CHUNK_OVER_BUDGET` | 0 | 0 | 6 | 27 | — |
| `quality = review` triage, demo | 0 | 0 | 6 | 27 | — |
| `quality = review` triage, combined | 0 | 0 | 11 | 30 | — |
| Cross-reader, demo decisions only | 1 | 1 | 0 | 11 | 0.6286 |
| Cross-reader, combined decisions only | 3 | 1 | 3 | 14 | 0.4815 |

`CHAR_RATIO_HIGH` flagged the FORGE heading-phrase miss and also a passing FORGE form case. `TABLE_RECONSTRUCTION_ABSTAINED` flagged a page with full measured phrase recall. The other listed codes supplied zero scoped WARN positives. An INFO-only OCR signal carries no defect verdict, and matched-table scoping leaves an absent table with nothing to attach its WARN to. The full per-code matrix is in the raw report. [Case decisions and all signal types](../../../data/interim/eval/defense-v1/forensics/qa.json)

Cross-reader checks compare declared values or geometry with a reader view of the source. The demo κ is based on 13 decisions and 20 abstentions, versus 33 QA decisions. Adding the local decisions expands the support to 21 and lowers κ. Verified provenance caveats have another purpose. They account for all 190 OCR-origin chunks, all seven source-print truncation notices and all 49 review indications in the demo coverage checks. This gives consumers reason and source evidence for known uncertainty. It leaves the human-case review recall above at zero. [Demo and combined calibration](../../../data/interim/eval/defense-v1/forensics/qa.json) · [Caveat coverage](../../../data/interim/eval/defense-v1/forensics/combined/evaluation.json)

## 6. What Track B actually gains

The deterministic check uses the 23 questions with gold evidence from the 31-question prototype set and the existing legacy ID remap. Events use K1 tables, chunks and page report dates. C4 was byte-identical to demo-v2 across all 17 files. The experiment used local BM25 and the event builder. Language-model answer quality is outside this measurement. [Compatibility command](../../../scripts/check_k1_graphrag_compat.py) · [Track B event builder](../../../graphrag/events.py) · [Ranks, mappings and events](../../../data/interim/eval/defense-v1/downstream/summary.json)

| Release | Daily-table events | Total events | NPT-labelled | Daily chunks with context | BM25 hit@5 | Unique question gold chunks mapped | All fact-cited chunks mapped | Legacy exact / near / unmapped |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| C0 raw Docling | 0 | 28 | 28 | 0/898 | 21/23 | 14/16 | 15/17 | 294 / 5 / 73 |
| C4 demo-v2 | 161 | 161 | 28 | 1,023/1,023 | 21/23 | 14/16 | 15/17 | 281 / 14 / 77 |
| Demo-v3 | 161 | 161 | 28 | 1,026/1,026 | 21/23 | 14/16 | 15/17 | 267 / 14 / 91 |

Each event in each release has a date, start, end, hours, end MD, activity code, description and chunk evidence. The NPT code applies to the 28 NPT events. C4 and demo-v3 have the same 161 date/start/end keys and matching scalar event fields. Disabling report context on demo-v3 leaves zero daily-table events and 28 NPT-derived events, with 481 rows skipped by the daily builder. Removing Operations Summary leaves 160 daily-table events and lets NPT supply the remaining one. The appendices' duplicated evidence protects the total on this package. [Event rows and controlled interventions](../../../data/interim/eval/defense-v1/downstream/summary.json)

Page fallback reaches 22/23 for all releases. The legacy-map count is 372 in each release, with more unmapped legacy chunks as files are repackaged. The two unmapped fact-cited chunks remain the same. The prototype BM25 scope is the AK-3 EOWR. Several demo-v3 improvements occur in other reports, where these questions offer no retrieval coverage. [Retrieval ranks and map summaries](../../../data/interim/eval/defense-v1/downstream/summary.json)

| Release or serializer | Scope | Chunks | Characters | BM25 tokens |
|---|---|---:|---:|---:|
| C0 raw Docling | All chunks | 1,335 | 639,186 | 116,518 |
| C4 demo-v2 | All chunks | 1,474 | 764,337 | 137,664 |
| Demo-v3 | All chunks | 1,470 | 737,071 | 132,412 |
| C0 raw Docling | Table chunks | 345 | 280,368 | 47,898 |
| C4 demo-v2 | Table chunks | 357 | 287,739 | 48,901 |
| Demo-v3 | Table chunks | 353 | 260,473 | 43,649 |
| Demo-v3 with joining disabled | Table chunks | 353 | 260,473 | 43,649 |
| Docling Markdown | Cached native table items | 366 | 306,407 | 49,412 |
| `span_once_keyed` | Same cached native table items | 366 | 300,195 | 48,307 |

The join rearranges logical tables and row references while preserving the table-text size totals on demo-v3. The `span_once_keyed` experiment reserialized the same 294 cached native table items with the same chunk budget. It saved 6,212 characters and 1,105 lexical tokens at the same chunk count. Demo-v3 uses the cache's default Docling Markdown, so those savings are a serializer experiment beside the release comparison. [Text-size breakdown and per-table replay](../../../data/interim/eval/defense-v1/downstream/summary.json)

## 7. Real-page OCR audit

The follow-up compares the locally installed RapidOCR small, EasyOCR English, Tesseract English and VietOCR engines on identical upright page images. The sample has two hybrid pages from each demo EOWR, selected at the one-third and two-thirds indices of that document's hybrid-page list. The control is the human-verified FORGE directional survey. The NEW DEV completion report contributes the first, middle and last OCR-routed pages, plus the first content pages after its daily-drilling and bit-record appendix separators. Source-image inspection added the two content pages after the initial scan sample proved to include a title page and a blank page. All initial observations remain in the evidence. [Inventory and installed model hashes](../../../data/interim/eval/defense-v1/ocr/inventory.json) · [Fixed sample and rendered image hashes](../../../data/interim/eval/defense-v1/ocr/sample.json) · [Initial sample](../../../data/interim/eval/defense-v1/ocr/initial_sample.json)

OCR runs use a two-thread CPU budget and 180 dpi images. Each NEW DEV scan also has a 216 dpi observation. These calls recognize full page images. Production hybrid conversion can retain native words and OCR only uncovered image regions, so this audit measures the OCR engines separately from Docling's layout and hybrid merging. Runtime is the recognition call after model loading, and memory is sampled RSS of the worker and its live children, including the loaded runtime. Model-load time is recorded separately. RapidOCR, EasyOCR and VietOCR retain recognition results at confidence 0.5. Tesseract uses the existing sparse-page benchmark command (`--psm 11`), with its returned words. The engines' confidence scores have different semantics. [Runner and engine adapters](../../../scripts/run_track_a_ocr_audit.py) · [Raw engine observations and summary](../../../data/interim/eval/defense-v1/ocr/summary.json)

The hybrid columns compare numeric-token and critical-keyword multisets with the visible native text layer. Raster content can contain additional values beyond that layer. The control score compares numeric tokens inside the reviewed table region with the frozen human reference. Neither measure checks table cell ownership. Scan agreement and scale stability compare exact numeric-token multisets without assigning a truth label to an engine. [Reference scopes and per-page differences](../../../data/interim/eval/defense-v1/ocr/summary.json)

The inventory contains 70 hybrid and 232 text pages in demo-v3. The hybrid sample is 68-32 pages 10 and 13, 56-32 pages 39 and 59, and AK-3 pages 12 and 20. The NEW DEV scan pages are 14, 26, 46, 54 and 65. The table uses the six hybrid pages and five scans at 180 dpi, plus the reviewed 56-32 page 22 control. Peak memory is the largest sampled RSS across those 180 dpi calls. [Inventory](../../../data/interim/eval/defense-v1/ocr/inventory.json) · [Per-page results](../../../data/interim/eval/defense-v1/ocr/summary.md)

| Engine | Hybrid native numeric tokens | Hybrid native keywords | Reviewed grid numeric tokens | Hybrid s/page | Scan s/page | Peak sampled RSS MiB |
|---|---:|---:|---:|---:|---:|---:|
| RapidOCR | 59/63 | 17/17 | 169/169 | 10.38 | 13.38 | 957.8 |
| EasyOCR | 57/63 | 17/17 | 159/169 | 66.41 | 53.36 | 3146.5 |
| Tesseract | 56/63 | 17/17 | 154/169 | 2.31 | 1.09 | 376.6 |
| VietOCR | 62/63 | 17/17 | 154/169 | 78.85 | 19.68 | 1109.6 |

The five scan pages contribute the following numeric-token totals when the same engine is rerun at 216 dpi. The aggregate uses multiset intersection and union. Pages 54 and 65 contributed zero numeric tokens from every engine at both scales. Their individual numeric Jaccards are undefined. [Scale observations and engine agreement](../../../data/interim/eval/defense-v1/ocr/summary.json)

| Engine | Shared numeric tokens | 180 dpi tokens | 216 dpi tokens | Numeric multiset Jaccard |
|---|---:|---:|---:|---:|
| RapidOCR | 649 | 658 | 660 | 0.9701 |
| EasyOCR | 497 | 534 | 618 | 0.7588 |
| Tesseract | 600 | 632 | 645 | 0.8863 |
| VietOCR | 607 | 642 | 662 | 0.8709 |

RapidOCR preserved the control's numeric inventory and was more stable across these scan scales than the other measured engines. Tesseract had lower recognition latency and sampled memory. VietOCR preserved three more native hybrid tokens than RapidOCR, with a higher measured cost on this English sample. These observations support retaining RapidOCR for the existing English path and evaluating Tesseract as an inexpensive independent check. They cover a small fixed sample and full-page engine calls. [Measured OCR results](../../../data/interim/eval/defense-v1/ocr/summary.json)

RapidOCR still missed four native hybrid tokens, including one occurrence each of `176`, `2` and `20` on AK-3 page 20. On the scanned depth diagram, the visually printed `4400` appears as `4400` in RapidOCR, `440` in Tesseract and `4900` in VietOCR. Small slanted labels near ruling lines are sensitive to recognition and scale. On this page, RapidOCR's own numeric scale Jaccard was 0.7692, below its aggregate result. The 180 dpi RapidOCR/Tesseract numeric Jaccard was 0.3333 on the diagram, 0.8624 on the daily-drilling text and 0.8209 on the bit record. Agreement and stability preserve a reason to inspect disputed source values. [Diagram render](../../../data/interim/eval/defense-v1/ocr/pages/osti_rrge-3_completion-p14-s2.5/image.png) · [RapidOCR diagram output](../../../data/interim/eval/defense-v1/ocr/engines/rapidocr/osti_rrge-3_completion-p14-s2.5.json) · [Tesseract output](../../../data/interim/eval/defense-v1/ocr/engines/tesseract/osti_rrge-3_completion-p14-s2.5.json) · [VietOCR output](../../../data/interim/eval/defense-v1/ocr/engines/vietocr/osti_rrge-3_completion-p14-s2.5.json) · [All disagreements](../../../data/interim/eval/defense-v1/ocr/summary.json)

The `ocr_unverified` caveat records OCR origin and the absence of independent source verification. Recognition confidence and a sampled control do not verify every quantity on a page. The implementation can exempt source-proved text-layer forms and table parts when their chunks carry no OCR flag. This is the precise scope behind the earlier OCR coverage check. [Caveat predicate](../../../src/graph_builder/corpus/provenance_caveats.py) · [OCR inventory and provenance counts](../../../data/interim/eval/defense-v1/ocr/inventory.json)

## 8. Silent demo switches on local non-demo PDFs

The follow-up exports the full demo-v3 profile and three individual removals from the same eight-document local conversion cache. These PDFs were already evaluated and inspected in E63. The check measures the registered components on that fixed group. The evaluator receives the demo first and the local variant second to preserve its `local_not_in_demo` group. Numeric and row-drop totals below use only the local human-verified cases. Each variant records the actual SHA-256 digests of the table, form, chunk and parent files, full record comparisons and recovery decisions. [Local ablation summary](../../../data/interim/eval/defense-v1/components_local/summary.json) · [Reproduction mode](../../../scripts/run_track_a_component_ablation.py)

| Local profile | Numeric exact | Rows dropped | Tables | Forms | Chunks | Parents | Tables / forms / chunks / parents SHA-256 |
|---|---:|---:|---:|---:|---:|---:|---|
| local_full | 58/393 | 58/111 | 198 | 16 | 811 | 654 | equal/equal/equal/equal |
| local_no_borderless_grids | 58/393 | 58/111 | 198 | 16 | 811 | 654 | equal/equal/equal/equal |
| local_no_ruled_panels | 58/393 | 58/111 | 198 | 16 | 811 | 654 | equal/equal/equal/equal |
| local_no_form_blocks | 58/393 | 58/111 | 198 | 16 | 811 | 654 | equal/different/different/equal |

All four packages validate. Borderless recovery stays silent on these PDFs. Ruled-panel recovery runs its proof check and abstains once with `survey/unproven_ruled_panel` on the Akutan directional survey; removing the rule removes that finding but changes no output records. The full run also records one `complex_grid/repartitioned` decision and one `activity_detail/unproven_activity_continuation` abstention. Those two decisions remain in all three removals. Exact SHA-256 values and per-record changes are retained with each variant. [Full findings and file hashes](../../../data/interim/eval/defense-v1/components_local/local_full/run.json) · [Ruled-panel removal](../../../data/interim/eval/defense-v1/components_local/local_no_ruled_panels/run.json) · [All comparisons](../../../data/interim/eval/defense-v1/components_local/summary.json)

Form blocks change 16 existing forms, 16 chunks and 16 page records on 78-32 pages 29–44, without adding forms or changing tables or parents. They add 34 field occurrences: blank `Equipment Problems:` and `Location Condition:` fields on every page, plus two duplicate `Comments:` entries. One duplicate comment is blank; the other repeats `Airlifted @ 980' had steady yield of 200 gpm`. Thus 33 additions are blank and the only nonblank addition duplicates a template value. The 45/45 reviewed template pairs remain correct in every variant. These observations establish activation, but demonstrate no additional factual coverage on this group. [Field-by-field diagnostic](../../../data/interim/eval/defense-v1/components_local/diagnostics.json) · [Form-block record comparison](../../../data/interim/eval/defense-v1/components_local/local_no_form_blocks/comparison.json)

The full export took 86.67 s; the borderless, ruled-panel and form-block removals took 36.17, 36.44 and 36.80 s. These are single sequential exports with a shared page-layout cache, so the first run includes cache misses and the differences cannot be attributed to component cost. Local results support retaining proof-gated abstention and requiring independent positive cases before claiming value for these switches. They do not establish that a component is silent on every layout. [Timing and cache implementation](../../../scripts/run_track_a_component_ablation.py) · [Run receipts](../../../data/interim/eval/defense-v1/components_local/summary.json)

## 9. Daily, event and cross-report consumption

The expanded replay uses the frozen daily, daily held-out, event, event held-out and cross-report gold files. These are team-written development and held-out question sets with the limitations recorded in each file. The daily scorer treats each fact's source pages as alternatives and reports both fact coverage and coverage of all listed source pages. A missing source day is counted as a miss. Questions with empty gold are excluded from retrieval denominators. [Daily development set](../../../graphrag/gold/ak3_daily_v0.json) · [Daily held-out set](../../../graphrag/gold/ak3_daily_heldout_v0.json) · [Expanded evidence](../../../data/interim/eval/defense-v1/downstream/expanded_summary.json)

The Track B `DateRouter` infers page dates from chunk text and section labels. The separate metadata-availability column checks whether the question's date has chunks on its gold pages through K1 `context.report_date`. Both checks use dates from the question. Gold pages are used only when scoring the retrieved results. [Date routing](../../../graphrag/retrieval.py) · [Expanded scorer](../../../scripts/run_track_a_downstream.py)

| Release | Question set | BM25 hit@5 | Date-routed hit@5 | Routed fact-page recall | Routed source-page recall | Metadata date has gold chunks |
|---|---|---:|---:|---:|---:|---:|
| C0 | Daily | 13/27 | 26/27 | 26/27 | 107/172 | 0/27 |
| C0 | Daily held-out | 10/23 | 22/23 | 22/23 | 81/141 | 0/23 |
| C4 | Daily | 11/27 | 18/27 | 18/27 | 57/172 | 27/27 |
| C4 | Daily held-out | 11/23 | 21/23 | 21/23 | 70/141 | 23/23 |
| Demo-v3 | Daily | 11/27 | 18/27 | 18/27 | 57/172 | 27/27 |
| Demo-v3 | Daily held-out | 11/23 | 21/23 | 21/23 | 70/141 | 23/23 |

Daily retrieval regresses despite complete metadata-date availability on the answerable gold questions. Removing section context restores plain BM25 to 13/27 and 10/23 and the legacy date router to 26/27 and 22/23. Removing operations recovery, joining, upright activity or report context leaves the full profile's daily retrieval scores unchanged. This isolates section context as the relevant intervention on these sets. [All five interventions and question-level decisions](../../../data/interim/eval/defense-v1/downstream/expanded_summary.json)

The legacy `page_dates` parser expects `Report For` followed by whitespace and a date. Exported form text uses `Report For: 12-Aug-16`, which the regex misses. Section context also removes report-date headings from the section field because they are report identity rather than section titles. For example, Appendix 27 page 1 chunk `ff5e766b8670b35da:s5:c0` has `section=null` and metadata date `12-Aug-16`; without section context its heading is `Report For 12-Aug-16`. The legacy consumer discards K1 context at chunk loading, then falls back to incomplete text-based date inference. In the full release, 24 metadata-dated pages have no inferred date and another 24 have a different inferred date. Disabling section context removes all 48 discrepancies. [Legacy regex and inference](../../../graphrag/retrieval.py) · [Chunk loader](../../../graphrag/data.py) · [Saved date inventories and heading examples](../../../data/interim/eval/defense-v1/downstream/expanded_summary.json)

A measurement-only router uses the exported `context.report_date` with the existing router's known-date filtering and no-known-date fallback policy. It restores full-profile daily hit@5 to 26/27 and held-out to 22/23. C0 has no date metadata, so this diagnostic falls back to plain BM25 there. It uses no gold pages for ranking and changes no production consumer. This counterfactual establishes the consumer integration gap; it does not claim a deployed fix or complete source-page recovery. [Measurement adapter](../../../scripts/run_track_a_downstream.py)

| Release | Metadata chunks | Metadata pages | Legacy inferred pages | Legacy dates missing or disagreeing | Metadata-route daily hit@5 | Metadata-route held-out hit@5 |
|---|---:|---:|---:|---:|---:|---:|
| C0 | 0 | 0 | 145 | n/a | 13/27 | 10/23 |
| C4 | 1023 | 145 | 121 | 48 | 26/27 | 22/23 |
| Demo-v3 | 1026 | 145 | 121 | 48 | 26/27 | 22/23 |
| Demo-v3 without section context | 1026 | 145 | 145 | 0 | 26/27 | 22/23 |

Event checks replay the previously recorded E28 plans for every question. Strict answer scoring compares normalized numeric values and dates with the gold answer set. The event-row comparison applies the same frozen plan to the recorded E28 event reference. Citation resolution requires each selected event to cite at least one chunk and all its cited IDs to exist in the current release. The stronger row-support check requires a cited chunk's table and row interval to contain matching date, start/end times, hours, depth and activity or NPT code. [Event development set](../../../graphrag/gold/ak3_events_v0.json) · [Event held-out set](../../../graphrag/gold/ak3_events_heldout_v0.json) · [Recorded development plans](../../../graphrag/results/E28_graph_fixed_seen.json) · [Recorded held-out plans](../../../graphrag/results/E28_heldout_graph.json)

| Release | Question set | Strict gold answers | Exact event selection | Gold event rows matched | Selected rows with valid chunk IDs | Selected rows with cited table-row support |
|---|---|---:|---:|---:|---:|---:|
| C0 | Events | 10/35 | 11/35 | 115/333 | 119/119 | 100/119 |
| C0 | Events held-out | 8/23 | 8/23 | 39/109 | 41/41 | 35/41 |
| C4 | Events | 33/35 | 35/35 | 333/333 | 333/333 | 333/333 |
| C4 | Events held-out | 22/23 | 23/23 | 109/109 | 109/109 | 109/109 |
| Demo-v3 | Events | 33/35 | 35/35 | 333/333 | 333/333 | 333/333 |
| Demo-v3 | Events held-out | 22/23 | 23/23 | 109/109 | 109/109 | 109/109 |

Report context drives the event gain: removing it reduces strict answers to 10/35 and 8/23. Removing operations recovery, joining, upright activity or section context preserves 33/35 and 22/23. Joining and upright recovery improve EOWR layouts outside these AK-3 daily questions. Without operations recovery, held-out cited row support falls to 107/109: the 23 August 21:15–0:00 event still has correct values but lacks a matching cited row in questions `g03` and `g14`. The NPT appendix partly substitutes for daily-table extraction. Event-row totals count repeated selections across questions, rather than unique events. [Event selections and row proofs by intervention](../../../data/interim/eval/defense-v1/downstream/expanded_summary.json)

Exact reference event selection reaches 58/58 questions, while strict gold answers reach 55/58. The gap comes from three pre-existing recorded plans. `t18` counts CASE events (6) when the question asks for days (4). `t32` incorrectly restricts the highest-hours code comparison to `DRIL`, returning no value instead of `WOD`. `g20` applies the same spurious filter, returning `DRIL` instead of `WELLHD`. Replaying the original E28 reference still reproduces its recorded result text on all 58 questions. That historical text-replay agreement is a different metric from gold-answer correctness. The frozen plans and gold remain unchanged. [Recorded plans](../../../graphrag/results/E28_graph_fixed_seen.json) · [Held-out plans](../../../graphrag/results/E28_heldout_graph.json) · [Actual values, gold and plans](../../../data/interim/eval/defense-v1/downstream/expanded_summary.json)

The cross-report probe names the three demo EOWRs. It compares the release's remapped chunk evidence and its original source pages, using BM25 and Track B's per-well BM25. Fact-page recall permits any listed source page for a fact. Document recall counts distinct gold source documents reached through those pages within each question. [Cross-report probe](../../../graphrag/gold/cross_report_probe.json) · [Expanded retrieval and event decisions](../../../data/interim/eval/defense-v1/downstream/expanded_summary.json)

| Release | BM25 mapped-chunk hit@5 | BM25 page hit@5 | Per-well page hit@5 | Per-well fact-page recall | Per-well document recall | Per-well all-fact hit@5 |
|---|---:|---:|---:|---:|---:|---:|
| C0 | 5/9 | 5/9 | 6/9 | 6/14 | 8/22 | 5/9 |
| C4 | 5/9 | 5/9 | 6/9 | 6/14 | 8/22 | 5/9 |
| Demo-v3 | 5/9 | 5/9 | 6/9 | 6/14 | 8/22 | 5/9 |

Cross-report scores are invariant across releases and all five component removals. Per-well retrieval reaches one more question, but 6/14 fact-page and 8/22 document recall show substantial remaining coverage gaps. The probe's fixed fact targets provide limited coverage of changed FORGE activity pages. This result supports neither a retrieval gain from demo-v3 nor saturation of cross-report retrieval. [Per-question retrieval hits](../../../data/interim/eval/defense-v1/downstream/expanded_summary.json)

Each expanded profile run took 0.73–1.50 s, including package reads, index construction and all five sets. On demo-v3, mean daily search time was 1.64–2.11 ms per answerable question across the two sets and three routing modes; mean event-plan execution was 0.15 ms on development and 0.11 ms on held-out questions. These are single-run local CPU timings, excluding answer generation. All follow-up work uses zero LLM calls, zero generation tokens and zero paid-API cost. OCR recognition time and memory are reported in §7, and local export time in §8. [Per-query timing receipts and input hashes](../../../data/interim/eval/defense-v1/downstream/expanded_summary.json)

## Tough questions and direct answers

| Reviewer question | Answer |
|---|---|
| Why use geometry rules when an 8B VLM could read the page? | The geometry interventions have measured, inspectable effects. Removing the activity rule loses 121 exact cells and 54 rows in its case. The boxes and counters let a reviewer audit those restorations. A VLM merits a paired run on layouts where the geometry evidence breaks down. [Component evidence](../../../data/interim/eval/defense-v1/components/summary.json) |
| Does 401/401 mean the system generalizes? | It describes sampled numeric cells in the seen demo. The same profile scored 58/393 on local non-demo numeric cells, and even the demo retained header and phrase errors. [Paired source groups](../../../data/interim/eval/defense-v1/parser/summary.json) |
| Would Accurate solve the Akutan errors? | It improved bit-row retention, regressed the directional survey, and left the liner, cement and mud numeric failures unresolved. An Accurate retry can be evaluated for diagnosed layout families before it earns a routing rule. [Raw parser cases](../../../data/interim/eval/defense-v1/parser/raw_accurate/evaluation.json) |
| Why is PyMuPDF in the manifest? | Demo-v3 records the readers behind its source proofs. Blocking PyMuPDF changes the recovery path and the 56-32 continuation. A PDFium-only package can validate structurally and still carry different evidence. [Clean-room audit](../../../data/interim/eval/defense-v1/readers/summary.json) |
| Are the geometry tolerances tuned to individual pages? | The registered values lie on measured plateaus. The sweep establishes margin on these document layouts. Transfer requires cases with different fonts, gutter widths and page transitions. [Sensitivity results](../../../data/interim/eval/defense-v1/sensitivity/summary.json) |
| Are the demo-silent switches useful on other reports? | On eight local PDFs, borderless recovery stays silent and ruled panels abstain once without changing records. Form blocks add 34 entries to existing forms, of which 33 are blank and one repeats a nonblank value. Positive information gain remains unproved on this group. [Local ablation](../../../data/interim/eval/defense-v1/components_local/summary.json) · [Field audit](../../../data/interim/eval/defense-v1/components_local/diagnostics.json) |
| Does real-page evidence support RapidOCR, and why keep `ocr_unverified`? | It preserves 169/169 reviewed numeric tokens and 59/63 native hybrid tokens, with scan scale Jaccard 0.9701. Tesseract is faster and smaller; VietOCR preserves 62/63 hybrid tokens. The sample does not verify all quantities or cell ownership, and the diagram still has disagreements. OCR-origin caveats remain justified. [Real-page audit](../../../data/interim/eval/defense-v1/ocr/summary.json) |
| Why keep a QA sidecar with κ near 0.11? | It records inspection clues and explains some exclusions. Calibration shows that it is a weak case-level defect detector. Candidate omissions and case-matched citation risks need their own checks. [Signal-level calibration](../../../data/interim/eval/defense-v1/forensics/qa.json) |
| Why can the validator pass an empty page? | A valid page record proves the page is represented and its references are consistent. The local table-of-contents pages satisfy that contract. Detecting missing searchable content requires source evidence and an explanation of intentional exclusions. [Local cases and empty pages](../../../data/interim/eval/defense-v1/forensics/local_evidence.json) |
| Did K1 lose the cement and mud numbers? | The saved cells contain the tested values. A reviewed header-count substitution recovers all sampled numeric hits in both cases. Mud still has missing row keys, so the package also has a genuine structural defect. [Alignment diagnostic](../../../data/interim/eval/defense-v1/forensics/alignment_diagnostics.json) |
| Should the text-recall gate be lowered because headings live in metadata? | The gate makes the current chunk-body contract visible. Decide which titles retrieval needs, exercise those titles with new held-out queries, and measure body recall and metadata discoverability as separate behaviors. [Missed-phrase evidence](../../../data/interim/eval/defense-v1/forensics/phrases.json) |
| Does a higher table score make GraphRAG better? | Event strict answers improve from 18/58 to 55/58 across the two sets. Daily date-routed retrieval regresses to 18/27 because the legacy consumer misses report dates; a measurement-only metadata router restores 26/27. Cross-report retrieval stays weak and unchanged. Consumption must be measured separately from extraction. [Expanded downstream evidence](../../../data/interim/eval/defense-v1/downstream/expanded_summary.json) |

## Engineering priorities

1. **Measure the PDFium-only evidence contract.** Independently label the extra grid inventory and require the p25–p26 continuation to preserve width and readable cells. Keep blank-column continuations in the test set so a fallback that loses a column is visible. [Reader comparison](../../../data/interim/eval/defense-v1/readers/summary.json)
2. **Separate representation failures from cell loss.** Add reviewed region, row-key and header-boundary checks on new reports. Prioritize mixed header/data bands such as the bit summary and continuation fragments such as the liner. Keep the official positional score intact during diagnosis. [Local forensics](../../../data/interim/eval/defense-v1/forensics/local_evidence.json)
3. **Surface omissions before a table ID exists.** Record source-region candidates and intentional index exclusions so QA can route absent tables and explain pages excluded from search. Calibrate the signals against independently reviewed cases, including examples with no matched record. [QA and omission evidence](../../../data/interim/eval/defense-v1/forensics/summary.md)
4. **Integrate K1 report dates in the retrieval consumer.** The metadata-router diagnostic restores the daily date-routing loss. A future consumer change should preserve the measured daily and held-out behavior, separately score listed source-page recall, and retain row-support checks for event citations. Review planner errors independently of extraction and add cross-report questions on the improved activity pages. [Expanded retrieval, date diagnosis and event proofs](../../../data/interim/eval/defense-v1/downstream/expanded_summary.json)
5. **Freeze broader transfer cases before changing rules.** Include additional report families, rotations, OCR pages and differing typography. The demo sweep provides useful operating margins, and the local comparison identifies where transfer is weak. [Paired conversion cases](../../../data/interim/eval/defense-v1/parser/summary.json) · [Geometry sweep](../../../data/interim/eval/defense-v1/sensitivity/summary.json)

## Verification

The follow-up verifier checks all seven added measurement tables against their JSON receipts, local evidence links, OCR source/image hashes, local record-file hashes and frozen downstream input hashes. It reruns the requested default-off and gate suites (12 tests) and compiles all Python files under `scripts/` into the ignored evidence directory. The protected production source, K1 profiles, gold and evaluator/gate configs have an empty diff. No sealed source was accessed. [Verifier](../../../scripts/verify_track_a_defense.py) · [Verification receipt](../../../data/interim/eval/defense-v1/verification.json) · [Follow-up test output](../../../data/interim/eval/defense-v1/followup_unittest.txt)

The original demo page-text gate remains blocking at the measured `0.9065`. The local-only report retains its empty-page and silent-record-drop misses. These measurements do not change acceptance thresholds or claim that those failures are resolved. [Demo gates](../../../data/interim/eval/defense-v1/forensics/demo/gates.json) · [Local gates](../../../data/interim/eval/defense-v1/forensics/local/gates.json)
