# E63 — Track A architecture defense

| Field | Record |
|---|---|
| Date | 12 December 2026 |
| Question | Which demo-v3 components affect extraction and deterministic GraphRAG consumption, where do results fail to transfer, and do real-page OCR and expanded Track B checks support the architecture? |
| Requirement | Evaluate the registered K1 architecture with fixed production settings, paired references, CPU measurements, and source-level failure traces. |
| Input | Frozen demo and eight local non-demo PDF sources, cached Fast conversions, fresh Accurate conversions, and the allowed NEW DEV RRGE-3 completion scan. [Conversion model artifacts](../../data/interim/eval/defense-v1/model_assets.json) · [OCR inventory and model hashes](../../data/interim/eval/defense-v1/ocr/inventory.json). No SEALED_TEST source was accessed. |
| Gold data | [Track A gold v1](../../configs/benchmarks/track_a_gold_v1.json), [prototype question evidence](../../prototype/gold), and the frozen daily, daily held-out, event, event held-out and cross-report sets in [Track B gold](../../graphrag/gold). Event replay uses the existing E28 plans unchanged. |
| Runtime | Pinned local Docling Python, CPU export, source-reader diagnostics, four OCR engines and BM25. Zero LLM calls, generation tokens and paid-API cost. Timings and sampled memory are recorded in the defense document; lexical BM25 tokens are separate from model tokens. |
| Outputs | [Measured tables, commands and interpretation](../tracks/A-ingestion/ARCHITECTURE_EVIDENCE_AND_DEFENSE.md). Raw run artifacts are kept in the ignored `data/interim/eval/defense-v1/` directory. |
| Status | Original E63 and all three follow-up measurements completed. Production extraction, profiles, gold and acceptance thresholds remain unchanged. [Follow-up verification](../../data/interim/eval/defense-v1/verification.json). |

The real-page OCR audit covers 12 distinct pages and 17 image observations per engine, including the five NEW DEV scans at two resolutions. RapidOCR preserves 59/63 native hybrid numeric tokens and 169/169 tokens in the reviewed grid; its scan scale stability is 0.9701. Tesseract has the lowest latency and sampled memory. Native-text consistency, reviewed token inventory and unlabelled scan agreement have separate evidential limits. [OCR results](../../data/interim/eval/defense-v1/ocr/summary.json)

All four local component variants validate and remain at 58/393 numeric exact with 58/111 rows dropped. Borderless recovery stays silent; ruled panels abstain once without changing output records. Form blocks change 16 existing forms, adding 33 blank entries and one duplicate nonblank comment. This measures activation without demonstrating additional factual coverage. [Hashes and scores](../../data/interim/eval/defense-v1/components_local/summary.json) · [Field differences](../../data/interim/eval/defense-v1/components_local/diagnostics.json)

Expanded downstream checks expose a consumer regression: daily date-routed hit@5 falls from C0's 26/27 to 18/27 in C4/demo-v3. Removing section context restores it; the measurement-only metadata-date router also restores 26/27 and held-out 22/23. The legacy parser misses or disagrees with K1 dates on 48 pages. Event strict answers improve from C0's 10/35 and 8/23 to 33/35 and 22/23; three frozen-plan errors explain the gap from perfect reference replay. Cross-report BM25 remains 5/9, with per-well retrieval at 6/9 and only 6/14 fact-page recall. [Expanded per-question outputs and input hashes](../../data/interim/eval/defense-v1/downstream/expanded_summary.json)
