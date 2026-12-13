# Note from Track A to Track B (13 December 2026)

**From:** Track A (Khai) · **To:** Track B (Tri) · **Ref:** [E63](../../experiments/E63-track-a-architecture-defense.md), [ARCHITECTURE_EVIDENCE_AND_DEFENSE.md §9](../A-ingestion/ARCHITECTURE_EVIDENCE_AND_DEFENSE.md#9-daily-event-and-cross-report-consumption)

## 1. Integration finding on `demo-v3` (and `demo-v2`): `DateRouter` drops K1 `context.report_date`

While running deterministic downstream Track B checks across `C0 → C4 (demo-v2) → demo-v3` (`E63`, commit `cb0fba0`), Track A found a consumer integration gap between K1 v1 metadata and Track B's `DateRouter`:

- **Symptom on `ak3_daily_v0` / `ak3_daily_heldout_v0`:**
  - `Date-routed BM25 hit@5` drops from **`26/27`** (raw `C0`) to **`18/27`** on `demo-v2` and `demo-v3` (`22/23` → `21/23` on held-out), even though **`27/27`** and **`23/23`** questions have 100% `context.report_date` coverage in K1 (`1,026/1,026` daily chunks across `145` pages).
- **Exact root cause (`48/145` dated pages affected: `24` missing, `24` mismatched):**
  1. [`graphrag/data.py`](../../../graphrag/data.py) (`Chunk` dataclass, lines 74–90, and `platform/k1_store.py` → `Chunk` conversion) discards `row["context"]["report_date"]` (and `context.well`) when loading K1 v1 chunks.
  2. [`graphrag/retrieval.py`](../../../graphrag/retrieval.py) (`page_dates()`, lines 282–312 — whose docstring notes *"A stand-in until K1 version 1 carries a report date"*) falls back to `REPORT_DATE = re.compile(r"Report For\s+(\d{2}-[A-Z][a-z]{2}-\d{2})")` (line 219) over `c.text` and `c.section`.
  3. In `demo-v2` / `demo-v3`, `section_context` removes `Report For 12-Aug-16` from `c.section` (because it is report identity, not a section heading), and K1 form chunks format the line with a colon (`Report For: 12-Aug-16`), which `REPORT_DATE` does not match. Continuation propagation (`current[doc]`) then carries the previous day's date across subsequent pages.
- **Measured effect of reading `context.report_date` (zero Track B code modified; tested in [`scripts/run_track_a_downstream.py`](../../../scripts/run_track_a_downstream.py)):**
  - Using K1 `context.report_date` (normalised to ISO `YYYY-MM-DD`, falling back to `page_dates()` only when `context.report_date` is absent, e.g. K1 v0 chunks) immediately eliminates all `48` page discrepancies and restores `Date-routed BM25 hit@5` on `demo-v3` to **`26/27`** (dev) and **`22/23`** (held-out).

### Suggested fix in Track B (left to Tri per standing cross-track rule `B-F65`)
1. Carry `report_date: str | None = None` (from `(row.get("context") or {}).get("report_date")`, normalised via `retrieval.normalize` when in `DD-Mon-YY` form, or ISO `YYYY-MM-DD`) on `graphrag.data.Chunk` (both file and PostgreSQL store loaders).
2. In `graphrag.retrieval.page_dates` / `DateRouter`, prefer `c.report_date` whenever present, keeping the existing text/section regex fallback for K1 v0 chunks (`data/processed/gdr_chunks_full.jsonl`).

## 2. Other Track B-relevant results from `E63`

- **Event lane (`ak3_events_v0` + `ak3_events_heldout_v0`, 58 recorded `E28` plans):** `demo-v3` matches **58/58** reference event selections (`333/333` dev and `109/109` held-out selected event rows have valid chunk IDs and verified cited table-row support; strict gold answers jump from `18/58` on `C0` to `55/58` on `demo-v3`, with the remaining 3 misses `t18`, `t32`, `g20` traced to pre-existing recorded `E28` query plans rather than K1 extraction).
- **Heading metadata vs chunk body (`b-page-text-recall`):** K1 stores standalone section headings (`Executive Summary`, `Drilling Summary`, `Management Summary`, `Weather Information`) in `chunk.section` rather than repeating them inside `chunk.text` (note that `Dense` / `embed_k1.py` already prepends `section` before embedding; check whether `BM25` in `graphrag/retrieval.py` indexes `f"{c.section or ''}\n{c.text}"` or `c.text` alone if heading keywords matter for lexical queries).
