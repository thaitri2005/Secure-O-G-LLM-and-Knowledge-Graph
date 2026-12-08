# Track A: tool selection rationale and licence audit

Status: Engineering evidence for owner review. Original selection record dated `2026-11-30`.

Evidence labels are **VERIFIED** for results run or observed here, **INSPECTED** for source inspection,
**REPORTED** for attributed statements, **UNKNOWN** for unchecked or absent evidence, and **NOT MEASURED** for
unmeasured outcomes. The final Source column cites table rows. Prose uses `[src: ...]`. Citations can point to a
whole file, inclusive lines (`file:N-M`), or a decision log entry (`file#ENTRY`). The checker verifies that numbers,
versioned licence identifiers and cited quotations occur in their cited scopes. The reproduction commands generate
the local evidence reports from repository scripts and the cached evaluation inputs.

All accuracy numbers below come from development (seen) documents of one report family and one annotator. They show
consistency on that data, not general accuracy on new PDFs.

## 1. Decision summary

| Area | Choice in the current pipeline | Main reason | Label | Source |
|---|---|---|---|---|
| Table structure | Docling with fast TableFormer, then geometry rules that copy text from the PDF text layer | Highest mean data-cell accuracy of the compared parsers on the annotated tables (85.1% vs 68.9% and 72.7%) | INSPECTED | `docs/tracks/A-ingestion/log.md#A-D03; explorations/ingestion/docs/evaluation.md:9` |
| Operations Summary tables | Specialised A-107 rule on top of Docling | Docling alone detected 77 of the 81 tables; the rule 81 (built on these tables) | INSPECTED | `docs/tracks/A-ingestion/log.md#A-F05; docs/experiments/TRACK_A_PROGRESS.md:58-66` |
| OCR, English drilling reports | RapidOCR small (PP-OCRv6) in the English corpus settings | Lowest CER on English scan200 (0.021) and fastest (13 s/page) | INSPECTED | `docs/experiments/E5-ocr-engine-benchmark.md:44-55; configs/corpus/drilling_reports_en.json:18` |
| OCR, Vietnamese material | VietOCR recognition with PP-OCRv6 detection (code default) | CER 0.052 vs EasyOCR 0.240 on Vietnamese scan200, 8 pages | INSPECTED | `docs/experiments/E5-ocr-engine-benchmark.md:44-55; src/graph_builder/corpus/ocr_engines.py:19` |
| Second PDF reader | pypdfium2 always; PyMuPDF when installed | pypdfium2 is BSD-3-Clause/Apache-2.0; PyMuPDF is AGPL-3.0 or commercial (section 5) | VERIFIED | `configs/benchmarks/track_a_evidence_summary_v1.json; docs/components/dependencies.md:65` |

"RapidOCR is fine for English DDR/EOWR, confirmed by MSc. Nguyen Anh Tuan": **REPORTED** by the Track A owner after
the Capstone review with the advisors. No document in the repository records it, and no OCR run was made for this document.

## 2. Layout and table parsers

Accuracy is the exploration's own metric: mean data-cell accuracy on nine annotated grid tables, whitespace-exact
positional scorer, one annotator with AI assistance. It is not directly comparable to the gold evaluator numeric-exact or
token-F1 rows of `scripts/evaluate_track_a_ingestion.py`, even where the tables overlap.

| Parser | Mean data-cell accuracy, 9 annotated tables | Detected, 10 gold tables | Detected, 81 Operations tables (seen) | Median s/page, A-501 machine conditions | Source |
|---|---|---|---|---|---|
| Docling fast TableFormer (base of chosen pipeline) | 85.1% | 10 | 77 | 2.6 (fresh conversion) | `docs/tracks/A-ingestion/log.md#A-D03; docs/experiments/TRACK_A_PROGRESS.md:58-66` |
| Docling accurate TableFormer | 68.9% | 10 | NOT MEASURED | 6.1 (sample only) | `docs/tracks/A-ingestion/log.md#A-D03; docs/experiments/TRACK_A_PROGRESS.md:58-66` |
| MinerU2.5-Pro-2604-1.2B, Q8_0 GGUF (the "1.2B document VLM" of A-D03) | 72.7% | NOT MEASURED | NOT MEASURED | NOT MEASURED | `docs/tracks/A-ingestion/log.md#A-D03; explorations/ingestion/docs/evaluation.md:9; explorations/ingestion/configs/experiments.json:14` |
| PaddleOCR-VL-1.6 (named candidate; the experiment registry names the engine `paddleocr_vl`, the version is from the exploration NOTICE) | NOT MEASURED | NOT MEASURED | NOT MEASURED | NOT MEASURED | `explorations/ingestion/configs/experiments.json:95-115; explorations/ingestion/NOTICE.md:65` |
| Camelot stream | NOT MEASURED | 9 | 74 (wrong column structure) | 0.1 to 0.6 (Camelot) | `docs/experiments/TRACK_A_PROGRESS.md:58-66` |
| Camelot lattice | NOT MEASURED | 4 | 20 | 0.1 to 0.6 (Camelot) | `docs/experiments/TRACK_A_PROGRESS.md:58-66` |
| pdfplumber (lines) | NOT MEASURED | 4 | 32 | 0.1 to 0.3 | `docs/experiments/TRACK_A_PROGRESS.md:58-66` |
| PyMuPDF `find_tables` | NOT MEASURED | 7 | 0 | 1.6 | `docs/experiments/TRACK_A_PROGRESS.md:58-66` |
| A-107 rule (specialised, one table format) | not applicable | not applicable | 81 (built on this data) | NOT MEASURED | `docs/experiments/TRACK_A_PROGRESS.md:58-66` |

No false-positive rate exists for any parser: the negative labels were unreliable (13 of 20 flagged pages held a table). [src: docs/tracks/A-ingestion/log.md#A-F05]
The only VLM win of at least ten points over fast TableFormer was the bit-summary table, 91/234 vs 10/234 cells, and the VLM output still had 31 columns against 26 annotated. [src: explorations/ingestion/docs/evaluation.md:9]

| Parser | Hallucination risk | Weights on disk | Determinism | Source |
|---|---|---|---|---|
| Docling fast + geometry rules | Low by design (INSPECTED): TableFormer predicts structure, cell text comes from the PDF text layer or OCR; the dual-reader source-grid path requires reader agreement | tableformer_fast.safetensors 145453276 bytes; layout docling-layout-heron model.safetensors 171658996 bytes | Cached K1 export compared in the progressive ablation | `configs/benchmarks/track_a_evidence_summary_v1.json; src/graph_builder/corpus/source_grids.py` |
| Docling accurate | Same mechanism as fast | tableformer_accurate.safetensors 212758388 bytes | NOT MEASURED | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| MinerU2.5 1.2B VLM | Higher (INSPECTED): a generative model writes the cell text. The exploration found an added fragment in VLM output that none of its nine same-page support settings rejected | Q8_0 GGUF 531066976 bytes, f16 projector 1325099808 bytes | NOT MEASURED | `explorations/ingestion/docs/evaluation.md:19-21; explorations/ingestion/configs/inputs.lock.json:385-392; explorations/ingestion/configs/inputs.lock.json:1765-1771` |
| Camelot, pdfplumber, PyMuPDF | Low (they copy text-layer tokens); main failure is wrong or missing structure | no model | NOT MEASURED | `docs/experiments/TRACK_A_PROGRESS.md:58-66` |

### Latency of the K1 build (whole pipeline, not per parser)

| Run | Code and settings | Time | Peak memory | Conditions | Source |
|---|---|---|---|---|---|
| A-F23 "Previous settings (before 24 Nov)" | main `efffa0d` | `k1` export 30 s | 205 MB | method in E62 | `docs/tracks/A-ingestion/log.md#A-F23` |
| A-F23 "Today's k1.json" | main `efffa0d` | `k1` export 104 s | 264 MB | method in E62 | `docs/tracks/A-ingestion/log.md#A-F23` |
| A-F23 "Settings after A-D07" | main `efffa0d` | `k1` export 88 s | 255 MB | method in E62 | `docs/tracks/A-ingestion/log.md#A-F23` |

These timings cover the earlier K1 profiles in the same run environment. [src: docs/tracks/A-ingestion/log.md#A-F23]

## 3. OCR engines

From E5: 11 born-digital pages rendered as synthetic scans (8 Vietnamese legal pages, 3 AK-3 pages), reference = the page's own text layer, times from a shared laptop with other jobs running. [src: docs/experiments/E5-ocr-engine-benchmark.md:8; docs/experiments/E5-ocr-engine-benchmark.md:42]

| Engine | Lang | Condition | Pages | CER | WER | Word recall | Vietnamese word recall | Invalid Vietnamese | s/page | Model size | Source |
|---|---|---|---|---|---|---|---|---|---|---|---|
| EasyOCR | vi | scan200 | 8 | 0.240 | 0.294 | 0.859 | 0.870 | 0.010 | 41 | 98 MB | `docs/experiments/E5-ocr-engine-benchmark.md:34-55` |
| EasyOCR | en | all conditions | 9 | 0.507 | 0.564 | 0.477 | n/a | n/a | 46 | 98 MB | `docs/experiments/E5-ocr-engine-benchmark.md:34-55` |
| RapidOCR small | vi | scan200 | 8 | 0.141 | 0.562 | 0.440 | 0.374 | 0.098 | 28 | 31 MB | `docs/experiments/E5-ocr-engine-benchmark.md:34-55` |
| RapidOCR small | en | scan200 | 3 | 0.021 | 0.044 | 0.998 | n/a | n/a | 13 | 31 MB | `docs/experiments/E5-ocr-engine-benchmark.md:34-55` |
| VietOCR (PP-OCRv6 detection) | vi | scan200 | 8 | 0.052 | 0.082 | 0.945 | 0.962 | 0.000 | 48 | 183 MB | `docs/experiments/E5-ocr-engine-benchmark.md:34-55` |
| VietOCR (PP-OCRv6 detection) | en | scan200 | 3 | 0.028 | 0.059 | 0.985 | n/a | n/a | 26 | 183 MB | `docs/experiments/E5-ocr-engine-benchmark.md:34-55` |

E5 compares character and word errors against the born-digital text layer after synthetic degradation. RapidOCR
small was fastest on the English synthetic sample. VietOCR had the lowest measured CER on Vietnamese synthetic
scans in the scan200 condition. E5 records a subsequent experiment finding invented Vietnamese text on dense
English forms. [src: docs/experiments/E5-ocr-engine-benchmark.md]

### Real English permit scans

The exploration used manual transcriptions of actual permit pages and exact critical-token substring matching.
The selection bar was 28 of 33 critical tokens across pages 23 to 25. [src: explorations/ingestion/docs/evaluation.md:41; explorations/ingestion/configs/experiments.json:108-115]
CER on the scanned form is diagnostic because reading order is conventional. [src: explorations/ingestion/docs/evaluation.md:41-43]

| Engine or path | Critical tokens | Source |
|---|---:|---|
| OCRmyPDF direct OCR layer | 29/33 | `explorations/ingestion/docs/evaluation.md:41` |
| Tesseract engine comparison | 29/33 | `explorations/ingestion/results/scanned-page-ocr/engines.json` |
| Tesseract inside the corpus converter | 20/33 | `explorations/ingestion/results/scanned-page-ocr/converter-tesseract.json` |
| OCRmyPDF followed by text conversion, exact raw punctuation | 26/33 | `explorations/ingestion/docs/evaluation.md:41-43` |
| RapidOCR, archived engine comparison | 27/33 | `explorations/ingestion/results/scanned-page-ocr/engines.json` |
| RapidOCR small, local replay on the same hash-verified PDF and transcriptions | 27/33 | `configs/benchmarks/track_a_evidence_summary_v1.json` |

OCRmyPDF is the selected path for the real permit scans in the exploration. RapidOCR remains the English corpus
setting and has the strongest English synthetic result among the tested E5 engines. The datasets and scored outcomes
differ. [src: explorations/ingestion/docs/evaluation.md:41-43; docs/experiments/E5-ocr-engine-benchmark.md:44-55; configs/corpus/drilling_reports_en.json:18]

### Negative results

- Hard-page VLM routing failed its registered page budget and required-page coverage on 788 pages from 49 documents. [src: explorations/ingestion/docs/evaluation.md:13-15]
  The broad, moderate and constrained routes selected 453/788, 429/788 and 139/788 pages and found 3/5, 3/5 and 1/5 required pages, respectively. [src: explorations/ingestion/docs/evaluation.md:13-15]
- All nine same-page token support configurations missed the invented fragment and exceeded the false-flag allowance.
  False flags ranged from 2/9 to 7/9 on visually correct pages. [src: explorations/ingestion/docs/evaluation.md:19-21]
  Words present elsewhere on a page can support an invented association. [src: explorations/ingestion/docs/evaluation.md:19-21]

## 4. Licence audit of installed packages

Produced by `scripts/audit_track_a_licenses.py` with the interpreter that builds K1 releases
(`explorations/ingestion/.venvs/docling`). Licences come from the installed package metadata (`License-Expression`,
then a short `License` field, then `Classifier: License ::`); pins come from `requirements.lock.txt`. "Imported from"
is where the first copy on `sys.path` lives: the docling venv itself ("interpreter venv"), the repository's main
`.venv` (added to the path of the docling venv), or the system Python site-packages. Flags: `drift` = installed version
differs from the lock pin; `copies` = more than one copy is installed; `copyleft` = GPL-family text in the metadata
(review flag, not a legal finding); `unpinned` = not in the lock.

| Package | Installed version | Imported from | Lock pin | Licence (installed metadata) | Flags | Source |
|---|---|---|---|---|---|---|
| docling | 2.141.0 | main .venv | 2.141.0 | MIT | | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| docling-core | 2.103.1 | main .venv | 2.103.1 | MIT | | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| docling-ibm-models | 4.0.4 | main .venv | 4.0.4 | MIT | | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| docling-parse | 7.22.4 | main .venv | 7.22.4 | MIT | | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| docling-slim | 2.141.0 | main .venv | 2.141.0 | MIT | | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| pypdfium2 | 5.14.0 | main .venv | 5.14.0 | BSD-3-Clause, Apache-2.0, dependency licenses | | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| rapidocr | 3.10.0 | main .venv | 3.10.0 | Apache-2.0 | | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| rapidocr-onnxruntime | 1.4.4 | system Python site-packages | not pinned | Apache-2.0 | unpinned | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| onnxruntime | 1.24.4 (second copy 1.31.1 in system site-packages) | interpreter venv | 1.31.1 | MIT License | drift, copies | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| **PyMuPDF** | **2.0** | **system Python site-packages** | **1.28.2** | **Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License** | **drift, copyleft** | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| pymupdf-layout | 2.0 | system Python site-packages | not pinned | UNKNOWN (no licence metadata) | unpinned | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| pymupdf4llm | 2.0 | system Python site-packages | not pinned | UNKNOWN (no licence metadata) | unpinned | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| pdfplumber | NOT INSTALLED in this interpreter | | not pinned | UNKNOWN | unpinned | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| camelot-py | NOT INSTALLED in this interpreter | | not pinned | UNKNOWN | unpinned | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| easyocr | 1.7.2 | main .venv | 1.7.2 | Apache License 2.0 | | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| vietocr | 0.3.13 | interpreter venv | not pinned (installed with `--no-deps`) | MIT License (classifier only) | unpinned | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| torch | 2.14.1 | main .venv | 2.14.1 | Apache-2.0 AND Apache-2.0 WITH LLVM-exception AND BSD-2-Clause AND BSD-3-Clause AND BSL-1.0 AND MIT | | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| torchvision | 0.29.1 | main .venv | 0.29.1 | BSD | | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| transformers | 5.20.2 | main .venv | 5.20.2 | Apache 2.0 License | | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| huggingface-hub | 1.33.0 | main .venv | 1.33.0 | Apache-2.0 | | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| opencv-python | 5.0.0.93 (metadata in system site-packages; `cv2` resolves to main .venv) | main .venv | not pinned | Apache 2.0 | unpinned | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| opencv-python-headless | 5.0.0.93 | main .venv | 5.0.0.93 | Apache 2.0 | | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| pypdf | 6.1.1 (second copy 6.18.0 in system site-packages) | main .venv | 6.1.1 | BSD-3-Clause | copies | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| jsonschema | 4.26.0 (second copy 4.26.0 in system site-packages) | main .venv | 4.26.0 | MIT | copies | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |
| filelock | 4.2.4 (second copy 4.2.6 in system site-packages) | main .venv | 4.2.4 | MIT | copies | `configs/benchmarks/track_a_evidence_summary_v1.json; requirements.lock.txt` |

pdfplumber and Camelot were used by the A-501 benchmark in separate exploration environments; they are not part of the
K1 pipeline, and their licences were not read here (UNKNOWN). Tesseract is a system executable, not a Python package,
and is not covered by the audit (UNKNOWN).

### Model weights

| Model files | Size | Licence | How the licence was found | Source |
|---|---|---|---|---|
| Docling layout, `docling-project/docling-layout-heron`, model.safetensors | 171658996 bytes | apache-2.0 | `license:` front matter of the model card in the local Hugging Face cache (not checked upstream) | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Docling TableFormer fast and accurate, `docling-project/docling-models` | 145453276 and 212758388 bytes | cdla-permissive-2.0 | same; the exploration NOTICE records "cdla-permissive-2.0, apache-2.0" for another revision of this repository | `configs/benchmarks/track_a_evidence_summary_v1.json; explorations/ingestion/NOTICE.md:68` |
| VietOCR `vgg_transformer.pth` and two config files (digests match the pins in code) | 151815373 bytes (weights) | Apache-2.0 | a code comment in `ocr_engines.py` and E5's engine table, not package metadata; the vietocr package metadata says MIT, so which licence governs the weights is UNKNOWN | `configs/benchmarks/track_a_evidence_summary_v1.json; docs/experiments/E5-ocr-engine-benchmark.md:38` |
| RapidOCR PP-OCRv6 det/rec small and the cls model, `data/interim/ocr_models/RapidOcr/` | 9929594, 21234383 and 585532 bytes | UNKNOWN | no licence file next to the models | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| EasyOCR craft_mlt_25k.pth and english_g2.pth | 83152330 and 15143997 bytes | UNKNOWN | no licence file next to the models | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| MinerU2.5-Pro-2604-1.2B (exploration only, not in the pipeline) | see section 2 | apache-2.0 (model card) | exploration NOTICE | `explorations/ingestion/NOTICE.md:63-64` |

## 5. PyMuPDF exposure and environment drift

PyMuPDF is dual-licensed under AGPL-3.0 or an Artifex commercial licence. [src: docs/components/dependencies.md:59-65]
The owner and team retain responsibility for the distribution and deployment decision.

| Fact | Value | Source |
|---|---|---|
| Pin in the main lock and the `qa` extra | PyMuPDF==1.28.2 | `requirements.lock.txt:72; pyproject.toml:28` |
| Copy imported by the Docling interpreter | PyMuPDF 2.0, from system Python site-packages | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Companion packages | pymupdf-layout 2.0 and pymupdf4llm 2.0, without licence metadata | `configs/benchmarks/track_a_evidence_summary_v1.json; docs/components/dependencies.md:61` |
| Reader versions in the demo baseline | PDFium 5.14.0 and PyMuPDF 2.0 | `configs/benchmarks/track_a_evidence_summary_v1.json` |

The K1 exporter includes active reader versions in the package identity. Source-grid and split-row repair have
reader-dependent paths. The QA extra also pins PyMuPDF. [src: src/graph_builder/corpus/k1_export.py; pyproject.toml:25-28]

### Default-on options of `configs/corpus/k1.json` and PyMuPDF (INSPECTED)

| Option (on by default) | Code path | Needs PyMuPDF` |
|---|---|---|
| `recover_source_grids`, `recover_complex_grids`, `recover_borderless_grids` | `source_grids.repair_document` | No. With PyMuPDF it reads PyMuPDF pages (`complex_grids.panels`, `rendered_grids.panels`) and publishes an ordinary grid only when PyMuPDF and PDFium words agree (`independently_proven`). Without it, the `pdfium_panels` branch reads cells from PDFium words alone and the two-reader check is skipped. `rendered_grids` and the unguarded `complex_grids` functions are only reached on the PyMuPDF branch. |
| `table_join` (`continuity.merge_split_rows`) | `split_rows.repair_document` | No. With PyMuPDF it compares PyMuPDF words; without it `read_panel_pdfium` reads PDFium rulings and glyphs. Its helpers `complex_grids.independent_words` (PDFium `source_page`) and `read_rectangles` (pure geometry) need no PyMuPDF; `word_data` takes a PyMuPDF page and is only called on the PyMuPDF branch. |
| `table_rules.ruled_panels` | `ruled_panels.repair_document` | No. The independent reader returns None without PyMuPDF and the panel keeps native extraction. |
| `table_rules.casing`, `table_rules.operations_summary`, `form_blocks`, `section_context`, `report_context` | `casing_tables`, `ops_tables`, form and context modules | No direct import of PyMuPDF; transitive calls not traced. |
| Manifest reader versions | `k1_export.pdf_readers` | No; records `pdfium` only. |
| Off by default (`repair_numeric_cells`, `repair_native_column_alignment`, `repair_scan_table_ink`, `recover_scan_grids`, `evidence_routing`) | `numeric_cells`, `column_alignment`, `scan_*`, `document_evidence` | The scan modules hold unguarded imports; turning these on without PyMuPDF is not supported. |

### PDFium-only export audit

Both exports used the same cached conversions and committed K1 settings. A fresh interpreter blocked imports of
`fitz` and `pymupdf` before exporting, and the candidate manifest recorded PDFium as its reader. The comparison found
6 of 17 files byte-identical, with 39 table IDs added, 3 removed and 5 changed. [src: configs/benchmarks/track_a_evidence_summary_v1.json]
The baseline had 288 tables and 1474 chunks. The PDFium-only build had 324 tables and 1510 chunks. [src: configs/benchmarks/track_a_evidence_summary_v1.json]

| Gold outcome | Baseline | PDFium only | Source |
|---|---:|---:|---|
| Numeric cells exact | 280/401 | 280/401 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Keyed cells exact | 0/12 | 0/12 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Exact form-pair recall | 206/206 | 206/206 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Page phrase recall | 88/97 | 88/97 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Correct joins | 14/14 | 13/14 | `configs/benchmarks/track_a_evidence_summary_v1.json` |

The join that changed was `jn-eowr-56-32-p25-26`, which split into separate tables in the PDFium-only release. [src: configs/benchmarks/track_a_evidence_summary_v1.json]
Of the 720 same-ID chunks with changed records, 12 changed text. All 720 changed their canonical end offset. [src: configs/benchmarks/track_a_evidence_summary_v1.json]

The PDFium-only source-grid branch recovers grids from PDFium glyphs and rulings. The dual-reader branch also
consults PyMuPDF and checks independent word agreement. Split-row repair and ruled-panel repair also have
reader-dependent paths. The report lists changed IDs, exact cell and record differences, reader evidence and the
gold metric deltas. [src: src/graph_builder/corpus/source_grids.py; src/graph_builder/corpus/split_rows.py; src/graph_builder/corpus/ruled_panels.py; configs/benchmarks/track_a_evidence_summary_v1.json]

## 6. Open risks

| Risk | Effect | Source |
|---|---|---|
| PyMuPDF is AGPL-3.0 or commercial and is present in the build interpreter | Distribution or service use may create obligations | `docs/components/dependencies.md:59-65; configs/benchmarks/track_a_evidence_summary_v1.json` |
| System Python reader and drifted ONNX runtime | Release identity depends on the installed versions | `src/graph_builder/corpus/k1_export.py; configs/benchmarks/track_a_evidence_summary_v1.json` |
| PDFium-only source-grid fallback uses one reader | Additional grids follow a different evidence path | `src/graph_builder/corpus/source_grids.py` |
| Weight licences UNKNOWN for RapidOCR and EasyOCR files, with conflicting VietOCR evidence | Unclear redistribution terms of model files | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| Development reports and single-annotator scores | Evidence covers the evaluated documents and settings | `explorations/ingestion/docs/evaluation.md` |

## 7. Progressive ablation

The registered stages exported the shared fast TableFormer cache. C1 applies the casing rule's upright source-layer
read, with converter-level orientation fixed by the cache. C3 introduces the remaining production rules and uses the
committed values of their repair switches. C4 adopts the entire committed K1 profile, including its form and context
settings. [src: configs/benchmarks/track_a_ablation_v1.json; src/graph_builder/corpus/casing_tables.py]

The C4 comparison found 17/17 byte-identical files and equal checksums. [src: configs/benchmarks/track_a_evidence_summary_v1.json]
Gold columns use counted, evaluated cases from the demo bundle and report agreement with the development references.
Context coverage uses all chunks.
NPT events can also be drilling events. [src: configs/benchmarks/track_a_evidence_summary_v1.json; graphrag/events.py]

| Stage | numeric exact | keyed-cell exact | exact form-pair recall | phrase recall | correct joins | Chunks | Tables | Forms | Context % | Drilling events | NPT events | Total events | Source |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| C0_raw_docling | 178/401 | 0/12 | 0/206 | 87/97 | 0/14 | 1335 | 288 | 0 | 0.00 | 0 | 28 | 28 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| C1_upright_casing | 196/401 | 0/12 | 0/206 | 87/97 | 0/14 | 1342 | 295 | 0 | 0.00 | 0 | 28 | 28 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| C2_multipage_join | 280/401 | 0/12 | 0/206 | 87/97 | 13/14 | 1342 | 282 | 0 | 0.00 | 0 | 28 | 28 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| C3_domain_table_repairs | 280/401 | 0/12 | 0/206 | 87/97 | 14/14 | 1347 | 288 | 0 | 0.00 | 0 | 28 | 28 | `configs/benchmarks/track_a_evidence_summary_v1.json` |
| C4_full_track_a | 280/401 | 0/12 | 206/206 | 88/97 | 14/14 | 1474 | 288 | 127 | 69.40 | 161 | 28 | 161 | `configs/benchmarks/track_a_evidence_summary_v1.json` |

The HTML spot-check embeds the upright source crops alongside extracted records for measured improvements and remaining
failures, including the unresolved AFE keyed-cell case and the activity table. [src: configs/benchmarks/track_a_evidence_summary_v1.json]


## 8. Reproduce

Run the following PowerShell commands from the repository root. The K1 experiments reuse the prepared demo corpus
and the OCR replay uses the locally cached models.

```powershell
$env:PYTHONPATH = 'src;tests'
$env:PYTHONDONTWRITEBYTECODE = '1'
$python = 'explorations/ingestion/.venvs/docling/Scripts/python.exe'
& $python scripts/audit_track_a_licenses.py --out data/interim/licenses/track_a_licenses.json
& $python -m pytest -q -p no:cacheprovider tests/test_audit_track_a_licenses.py
& $python scripts/run_track_a_ablation.py
& $python scripts/run_zero_agpl_audit.py
& $python explorations/ingestion/experiments/scanned_page_ocr.py --rapidocr-out data/interim/eval/ablation-v1/permit_rapidocr.json
& $python scripts/check_selection_citations.py
```
