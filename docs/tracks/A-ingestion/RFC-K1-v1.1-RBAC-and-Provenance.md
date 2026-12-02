# RFC: K1 v1.1, record-level access labels and provenance caveats

| | |
|---|---|
| Status | **PROPOSED**. Needs agreement from Track B (GraphRAG) and Track C (platform) before anyone builds on the v1.1 part. |
| Version | 0.1, 2026-11-30 |
| Author | Track A |
| Changes K1 v1? | No. `schemas/k1_*.schema.json`, the six JSONL files, `manifest.json` and `SHA256SUMS` stay as they are. |
| Available now | The sidecar path (section 2): `security_metadata.jsonl` next to the QA ledger, written by `graph_builder.corpus.sidecars`. |

## 1. Why

K1 v1 has no field that says who may read a record. Daily drilling reports mix operational facts (depth, mud,
operations) with financial ones (AFE amounts, daily and cumulative cost). The AK-3 appendices show both editions of the
same report: appendix 27 prints `---` in every cost field, appendix 28 prints the amounts. A retrieval system that
serves every chunk to every user leaks the financial edition to field roles.

Two constraints shape the proposal:

- K1 v1 schemas use `additionalProperties: false`, and `package_identity` hashes them, so a new field changes every
  release identity and breaks v1 consumers.
- A release folder is immutable and fully listed in `SHA256SUMS`; `k1_validate.check_checksums` reports any extra
  file as `not listed in SHA256SUMS`.

So the labels ship now as a **sidecar outside the release**, and an **opt-in v1.1** moves them into the records later,
behind an export flag, once Tracks B and C agree.

## 2. What exists now (K1 v1 compatible)

### 2.1 Location and binding

`graph_builder.corpus.sidecars.write_sidecars(release, out)` writes, by default, to
`data/interim/qa/<release dir name>/`, the same folder the `qa` command uses for `qa-ledger.json`. The command-line
entry points (`python -m graph_builder.corpus k1 ...` with sidecars on by default, and the standalone
`python -m graph_builder.corpus sidecars [CORPUS] --release <release_dir>`) are being wired in the same work package
(WS4); until then the Python API is the entry point.

```
data/interim/qa/<release dir>/
  security_metadata.jsonl     one row per file, page, parent, table, form and chunk   (k1-security/1)
  provenance_caveats.jsonl    planned (WS6): one row per record with a caveat          (k1-provenance-caveats/1)
  template_decisions.json     planned (WS4): template profile decisions, k1 path only  (k1-template-decisions/1)
  sidecars-manifest.json      written last; binds the folder to one release            (k1-sidecars/1)
  qa-ledger.json ...          existing QA artefacts
```

`sidecars-manifest.json` holds a `release` block with the same names as the QA ledger `link`:
`release_dir_name`, `sha256sums_sha256` (sha256 of the release's `SHA256SUMS`), `manifest_identity`
(`manifest.json` `identity`), `corpus_fingerprint`, `manifest_schema_version`; plus the sha256 and row count of every
data file, the LF-normalised sha256 of every config and schema used, and the `inputs` that were evaluated.

### 2.2 Consumer rule (fail closed)

A consumer must, before using any sidecar row:

1. read `sidecars-manifest.json`; it must exist and validate against
   `configs/corpus/sidecar_schemas/sidecars_manifest.schema.json`;
2. check `release.sha256sums_sha256 == sha256(<served release>/SHA256SUMS)` and
   `release.manifest_identity == <served release>/manifest.json identity`;
3. check that each file it reads matches `files[name].sha256` and `files[name].rows`.

Any failure means "no sidecar". For security metadata that means **deny**: a record without a verified security row is
invisible. A data file without a valid manifest is never used. The reference implementation is
`graph_builder.corpus.sidecars.verify_sidecars` / `load_verified_sidecars` (Python); other languages re-implement the
three checks. A copied release (for example `data/interim/k1/demo-v2`) keeps the same `SHA256SUMS` and identity, so its
sidecars remain valid after the copy.

### 2.3 Security row (`k1-security/1`)

Schema: `configs/corpus/sidecar_schemas/security_metadata.schema.json`. Every row has all keys (`null` when not
applicable). Unique key: `(record_type, file_id, record_id, page)`.

```json
{"schema_version": "k1-security/1", "release_identity": "8076e9d2...", "record_type": "table",
 "record_id": "f4f05215feea85339:t3", "file_id": "f4f05215feea85339", "page": null, "chunk_id": null,
 "table_id": "f4f05215feea85339:t3", "form_id": null, "parent_id": null,
 "sensitivity": "confidential_financial", "allowed_roles": ["executive", "finance_controller", "operations_manager"],
 "decision": "signal", "inherited_from": null,
 "signals": [{"rule_id": "fin_table_column", "tier": "confidential_financial", "where": "header",
              "location": {"row": 0, "col": 2}, "label": "AFE Amount", "value_shape": "money", "page": 3}],
 "masked_signals": [], "rules_sha256": "...",
 "restricted_field_indices": null, "reference_text_restricted": null,
 "sensitivity_baseline": null, "sensitivity_max": null, "contains_tiers": null,
 "whole_document_roles": null, "restricted_record_count": null}
```

Tiers and roles (from `configs/corpus/access_control.json`):

| Tier | Rank | `allowed_roles` |
|---|---|---|
| `technical_standard` | 0 | drilling_engineer, well_site_geologist, operations_manager, executive |
| `operational_internal` | 1 | drilling_engineer, well_site_geologist, operations_manager, executive |
| `confidential_financial` | 2 | operations_manager, finance_controller, executive |

How a tier is decided:

- **Baseline** from the file's `document_type` (`daily_report` and `other` -> `operational_internal`, everything else
  -> `technical_standard`). The baseline never makes a record confidential.
- **Signals** from the record's own printed content only: form fields (label rule on the key, value or mask on the
  value), every line of a form's `reference_text` (the whole page text layer), table column headers with their body
  values, every table cell, every chunk line. Lines are split at Markdown `|` cell borders, then at colons; label rules
  are anchored at the colon. Currency amounts (`$1,250`, `>$100K`, `VND 1.714.090`) are signals anywhere.
  A printed mask (`---`, `n/a`, `*`) is recorded in `masked_signals` and never raises the tier. A printed zero under a
  cost label counts as a value (provisional owner decision, addendum R3-1 point 4).
- **Propagation:** table = max(baseline, own, its chunks); table chunk = max(table, own); form = max(baseline, own
  fields, own `reference_text`, its chunk); form chunk = max(form, own); text chunk = max(baseline, own);
  parent = max of its child chunks; page = max of the records on that page; file rows carry `sensitivity_baseline`,
  `sensitivity_max`, `contains_tiers`, `allowed_roles` (roles of the baseline) and `whole_document_roles` (roles of
  `sensitivity_max`).
- **Decision:** `signal` (own content reached the tier), `inherited` (with `inherited_from` ids) or `baseline`
  (no content evidence; this is also what an unknown template gets).

Evidence never holds a restricted value: a signal stores the rule id, the printed label (or `null` for a bare currency
amount), the location (`field_index`, `row`/`col`, or `line`/`start`/`end`) and the value shape. No hash of the value is
stored, because an unsalted hash of a short number can be reversed by enumeration.

Access is per record. `restricted_field_indices` and `reference_text_restricted` on form rows are hints for a later
field-level redaction step (backlog B-2), not permission to serve parts of a restricted form.

### 2.4 Measured on the baseline release (VERIFIED, 2026-11-30)

Release `data/interim/k1-baseline-f2d7097` (byte copy of demo-v2 at `f2d7097`), standalone run, 3,367 rows. Files are
named here by matching their sha256 with the PDFs in `data/raw`; the classifier never sees names.

| File | `sensitivity_max` | Confidential records |
|---|---|---|
| AK-3 appx 27 (daily report, no-cost edition) | operational_internal | 0; cost fields masked (`AFE ($)`, `AFE No.`, `Actual ($)`, `Daily Cost / Mud ($)`, `Well Cost ($)`) |
| AK-3 appx 28 (daily report, cost edition) | confidential_financial | 28 forms, 24 tables (all 24 with an `AFE Amount` header), 52 chunks, 52 parents, 28 pages |
| AK-3 appx 29 (graphical daily report) | confidential_financial | 2 chunks (`Daily Cost: <amount>`) |
| AK-3 appx 30 (summary daily report) | operational_internal | 0 |
| 68-32 EOWR | confidential_financial | 1 table + its 2 chunks; no escalation through `Tel No.`. **False positive on the rendered page**: the K1 table cell reads `Totals: Well Cost ($): 0/0`, but the page prints `Well Cost ($): ---` and the `0/0` belongs to the `(act./plan)` row below (extraction merged two rows) |
| 56-32 EOWR | confidential_financial | 5 tables and 7 chunks with `>$35K`, `~$20K`, `>$100K` |
| AK-3 EOWR, appx 23 | baseline | 0 |

These are design-set documents (the rules were written while looking at them). They show the rules do what they say on
this data; they are not evidence for other operators or templates.

## 3. Query-filter contract (proposed for Tracks B and C)

1. **Deny by default.** A record is visible to role R only if a verified security row (section 2.2) exists for it and
   R is in its `allowed_roles`. No row, an unverified sidecar, or a sidecar for another release -> invisible.
2. **Filter before ranking.** Filters run before BM25/vector scoring, graph expansion and any LLM context assembly, so a
   hidden record can never influence an answer.
3. **Whole-document and page artefacts.** `text/<file_id>.txt` and any file-level text use the file row's
   `whole_document_roles`. Full-page renders and page text use the page row. A crop of a record's region uses that
   record's row. Parents use their own row (the max of their children). `pages.jsonl` digests carry no text.
4. **Form `reference_text`** is the whole page text layer and is served only under the form's own `sensitivity`, which
   already includes the `reference_text` signals.
5. **Not covered by the sidecar; rule to apply:**
   - `manifest.json` detail fields (`documents`, `form_conflicts`, `pages_without_context`, `table_findings` can quote
     printed values) and `legacy_chunk_ids.json`: serve only under the most restrictive `whole_document_roles` of the
     release's files.
   - The version 0 bundle `data/processed/gdr_chunks_full.jsonl` has no security rows and holds 56-32 text such as
     `>$100K`: once RBAC is on it must not be served to roles below `confidential_financial`, or Track B rebuilds from K1.
   - QA ledgers, evaluation reports and sidecar `masked_signals` are local engineering artefacts, not end-user content.
6. **Events and facts built from several records** take the most restrictive tier of their sources.

### 3.1 Track C (PostgreSQL), sketch only

No file under `platform/` is changed by this RFC. A possible load target:

```sql
CREATE TABLE k1_security (
    release       text NOT NULL REFERENCES k1_releases ON DELETE CASCADE,
    record_type   text NOT NULL CHECK (record_type IN ('file','page','parent','table','form','chunk')),
    file_id       text NOT NULL,
    record_id     text,                 -- NULL for page rows
    page          integer,              -- set for page rows
    sensitivity   text NOT NULL,
    allowed_roles text[] NOT NULL,
    rules_sha256  text NOT NULL,
    PRIMARY KEY (release, record_type, file_id, record_id, page)
);
-- retrieval: ... JOIN k1_security s ON s.record_type = 'chunk' AND s.record_id = c.chunk_id
--            WHERE :role = ANY(s.allowed_roles)          (or a row-level-security policy on chunks)
```

The loader runs the consumer rule (2.2) first and loads nothing when it fails, so the join above returns no rows
(deny by default). Note that a nullable column cannot be part of a PostgreSQL primary key; Track C chooses the real key
(for example a generated surrogate plus a unique index with `NULLS NOT DISTINCT`).

### 3.2 Neo4j

Node property `allowed_roles` copied from the source records; every traversal hop filters
`WHERE $role IN n.allowed_roles`. A node or relationship built from several records takes the most restrictive set.

### 3.3 Track B (GraphRAG)

Filter the candidate chunk ids by role before BM25/vector scoring; drop graph facts whose source chunks are not all
visible to the role; never put a hidden chunk into the LLM context.

## 4. Opt-in K1 v1.1 (proposal only; no schema file is changed)

Behind an export flag (for example `k1 --format 1.1`), a release would carry the labels inside its records and
`manifest.schema_version` would become `"1.1"`. v1 consumers keep reading v1 releases; a v1.1 release is never
published under a v1 name. The diffs below are proposals, shown here only.

`schemas/k1_file.schema.json`:

```diff
   "properties": {
     ...
+    "access": {
+      "type": "object", "additionalProperties": false,
+      "required": ["sensitivity_baseline", "sensitivity_max", "allowed_roles", "whole_document_roles", "rules_version"],
+      "properties": {
+        "sensitivity_baseline": {"enum": ["technical_standard", "operational_internal", "confidential_financial"]},
+        "sensitivity_max":      {"enum": ["technical_standard", "operational_internal", "confidential_financial"]},
+        "allowed_roles":        {"type": "array", "items": {"type": "string"}, "minItems": 1},
+        "whole_document_roles": {"type": "array", "items": {"type": "string"}, "minItems": 1},
+        "rules_version":        {"type": "string", "description": "sha256 of the access rules"}
+      }
+    }
   }
```

`schemas/k1_chunk.schema.json` (the same `access` and `caveats` blocks for `k1_table` and `k1_form`):

```diff
   "properties": {
     ...
+    "access": {
+      "type": "object", "additionalProperties": false, "required": ["sensitivity", "allowed_roles"],
+      "properties": {
+        "sensitivity":   {"enum": ["technical_standard", "operational_internal", "confidential_financial"]},
+        "allowed_roles": {"type": "array", "items": {"type": "string"}, "minItems": 1}
+      }
+    },
+    "caveats": {
+      "type": "array",
+      "items": {"type": "object", "additionalProperties": false, "required": ["tag", "code"],
+                "properties": {"tag": {"type": "string"}, "code": {"type": "string"}}}
+    }
   }
```

Both blocks are optional in v1.1, so a v1.1 validator also accepts v1 rows. Evidence (`signals`, `masked_signals`)
stays in the sidecar; only the decision moves into the record. Provenance caveats (`caveats`) come from the WS6 sidecar
`provenance_caveats.jsonl` (tags such as `truncated_source_print`, `ocr_unverified`, `multipage_stitch`,
`rotated_source`); their sidecar format is defined with that work and is not yet part of this RFC's verified scope.

## 5. Limitations (stated, not hidden)

- **Under-restriction on unknown templates.** Cost values printed without a cost/currency label or a currency sign,
  values inside images, scanned pages read by OCR with mangled labels, and real Vietnamese cost templates are not
  detected. Mitigation: deny by default on missing rows, the VPI UAT step, and the held-out check (section 6).
- **Known forms the frozen rules miss** (confirmed with synthetic strings; the record stays at its baseline with
  `decision: "baseline"`, which looks the same as a clean record):
  - A `USD` prefix with a space: `Daily Cost: USD 1,250` and free-text `USD 1,250` give no signal. The label reads
    `USD` as its value, and the currency-amount pattern accepts only `$`, `US$`, `VND ` and `₫` as prefixes.
    `Daily Cost: 1,250 USD` is detected (through the label).
  - Table column headers `Cum. Cost` and `Job Cost` over plain numbers give no column signal: the column rule has
    `Cum`/`Cumulative` without the dot and no `Job`, although the label rule accepts `Cum. Cost:` and `Job Cost:`.
    Such a table is escalated only if another cell prints a cost label with a value or a currency sign.
  - Bare-word cost column headers (`Actual`, `Variance`, `Spent`), and currency written after the number without a
    cost label (`1.714.090 đ`, `1,250 USD`).
  Widening these patterns changes the frozen rules file, so it waits for an owner decision and a new freeze.
- **Labels follow the extracted text, not the page.** The classifier reads K1 records. When extraction joins text from
  different rows or cells, a label can be paired with a value that is not its own. On 68-32 this produced a false
  positive (section 2.4). The same mechanism could separate a printed value from its label and produce a false
  negative; no such case was found in the samples checked, but no systematic check was made.
- **Over-restriction.** Access is per record, so all 27 appx 28 header forms (which also hold well, depth and operations
  fields) are hidden from `drilling_engineer` and `well_site_geologist`; the same facts stay readable in appx 27.
- **Printed zero = value** (on the rendered page, appx 28 report 17 page 3 prints `Total Daily Rental Cost $: 0`, which
  escalates that weather/rental form). Provisional owner decision; can be flipped in the rules only by a reviewed
  change.
- The labels describe what is printed. They are not a legal or contractual classification.

## 6. Held-out check

The rules file was frozen (LF-normalised sha256 recorded in the Track A task folder) before any run on five AK-3
appendices that were not used to write the rules (02 cost-vs-depth, 03 AFE-vs-actual, 24 well info, 25 well summary,
31 BHA summary). Expected outcomes were written down before the run. The run itself and its results belong to the
integration step (WS2); until it is recorded in `log.md` the held-out result is **NOT EVALUATED**. A pass would be
evidence for one well and one software family only.

## 7. Open items for sign-off

| # | Question | Owner |
|---|---|---|
| 1 | Accept deny-by-default and filter-before-ranking (section 3) as the retrieval contract? | Track B, Track C |
| 2 | Load `security_metadata.jsonl` into PostgreSQL (3.1) and Neo4j (3.2), or wait for v1.1 records? | Track C |
| 3 | Treatment of the v0 bundle `data/processed/gdr_chunks_full.jsonl` once RBAC is on (3, point 5). | Track B |
| 4 | Role names: are the four field/management roles and `finance_controller` the right set for VPI? | Owner, VPI advisor |
| 5 | v1.1 export flag name and whether `access`/`caveats` become required in a later version. | All tracks |
| 6 | Printed zero under a cost label: value (current) or mask? | Owner |
