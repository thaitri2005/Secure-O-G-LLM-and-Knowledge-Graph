# VPI NDA onboarding: running Track A ingestion offline on confidential PDFs

Status: PROPOSED standard operating procedure (Track A, WS4). It needs the owner's and VPI's agreement before use on
real NDA data. The commands below were each run once on a synthetic PDF on the development machine
(`.agents/tasks/track-a-6ws-2026-11-30/ws4-sop-commands.txt`); they were not run on VPI data.

## 1. What the offline mode does and does not do

`--offline` on any corpus command (or `"offline_nda_mode": true` in `configs/corpus/offline_nda.json`) turns on
`src/graph_builder/corpus/offline_guard.py`:

| Step | When | Effect |
|---|---|---|
| Environment | before logging and before Docling is imported | `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `HF_DATASETS_OFFLINE=1`, `DISABLE_MODEL_SOURCE_CHECK=True` |
| Socket block | same | in this Python process, any connection or name lookup to a host other than loopback (`127.0.0.0/8`, `::1`, `localhost`) raises `OfflineViolation` |
| Download commands | same | `models` and `add --url` stop with `FAIL: offline mode: network download disabled` |
| Git-ignore check | same, before anything is written | every path argument inside the repository (`CORPUS`, input files, `--out`, `--sidecar-out`, `--release`, and the default output root `data/interim/qa`) must be git-ignored (`git check-ignore`); otherwise `FAIL: offline mode: ... is not git-ignored` and exit 1. If git cannot answer, the path is refused too (`cannot confirm`). Paths outside the repository are not checked by git and are reported as `outside_repository`. |
| Weight preflight | after the corpus is opened | lists missing local OCR model files and Docling weights (Hugging Face cache, `local_files_only`); missing weights stop `process` with exit 1 and are a warning for `k1`, `export`, `analyze`, `status` |
| Report | end of the command | the JSON result of `k1`, `qa`, `sidecars` and `process` gets an `offline` key with all of the above |

Limits (read before relying on it):
- The socket block covers only the Python process that runs the command. Subprocesses, other programs, browser
  sessions, sync clients (OneDrive, Dropbox, Google Drive) and the operating system are not covered. It guards against
  mistakes; it is not a security boundary. Network isolation of the machine (no network adapter, or a firewall rule)
  is the real control.
- The git-ignore check protects against committing NDA files by mistake. It does not encrypt, does not prevent
  copying, and does not check folders outside the repository.
- Without `--offline` and with `offline_nda_mode: false` (the default), nothing changes: the commands behave exactly as
  before.

## 2. Machine preparation (on an online machine, before the NDA data arrives)

1. Clone the repository at the agreed commit and create the Docling environment as in
   `explorations/ingestion/README.md`. Record `git rev-parse HEAD`.
2. Download the OCR models once: `python -m graph_builder.corpus models --models data/interim/ocr_models`
   (this command is refused under `--offline`, so it must run online).
3. Make sure the Docling weights are in the Hugging Face cache by converting any public PDF once
   (`python -m graph_builder.corpus process <public corpus>`). The repositories that the installed Docling 2.141.0
   uses are listed in `configs/corpus/offline_nda.json` (`docling-project/docling-layout-heron`,
   `docling-project/docling-models@v2.3.0`).
4. Copy to the offline machine: the repository folder, the virtual environment, `data/interim/ocr_models/` and the
   Hugging Face cache folders `models--docling-project--docling-layout-heron` and
   `models--docling-project--docling-models` (under `%USERPROFILE%\.cache\huggingface\hub` on Windows).
5. Write a SHA256 list of the copied model files on both machines and compare them:
   ```
   python -c "import hashlib, pathlib, sys; [print(hashlib.sha256(p.read_bytes()).hexdigest(), p.as_posix()) for root in sys.argv[1:] for p in sorted(pathlib.Path(root).rglob('*')) if p.is_file()]" data/interim/ocr_models > model-sha256.txt
   ```
   The two lists must be identical.
6. On the offline machine, check the preflight without any NDA data:
   `python -m graph_builder.corpus status data/corpora/vpi-nda --offline` after step 4 of section 4 (every
   `preflight` entry `ok`; an `UNKNOWN` or `missing` entry means the copy is incomplete).

## 3. Where NDA files go

- Input PDFs: `data/raw/` or a folder under `data/corpora/` (both git-ignored by `.gitignore`).
- Corpus, K1 releases and sidecars: `data/corpora/<name>/` and `data/interim/qa/<release dir>/` (git-ignored).
- Check every location before copying anything into it:
  ```
  git check-ignore -v data/corpora/vpi-nda/x.pdf
  git check-ignore -v data/interim/qa/x
  ```
  Each must print the matching `.gitignore` line. No output means the path is NOT ignored: do not use it.
- Never place NDA files in `docs/`, `tests/`, `configs/` or the repository root.

## 4. Command sequence (offline machine, repository root, Docling environment active, `PYTHONPATH=src`)

```
python -m graph_builder.corpus init data/corpora/vpi-nda --config configs/corpus/default.json --offline
python -m graph_builder.corpus add data/corpora/vpi-nda data/corpora/vpi-nda-input --recursive --license-id vpi-nda --offline
python -m graph_builder.corpus status data/corpora/vpi-nda --models data/interim/ocr_models --offline
python -m graph_builder.corpus process data/corpora/vpi-nda --models data/interim/ocr_models --offline
python -m graph_builder.corpus k1 data/corpora/vpi-nda --name vpi-v1 --models data/interim/ocr_models --k1-config configs/corpus/k1.json --offline
python -m graph_builder.corpus qa data/corpora/vpi-nda --release <export path printed by k1> --offline
python -m graph_builder.corpus sidecars data/corpora/vpi-nda --release <export path printed by k1> --offline
```

- `k1` writes the release under `data/corpora/vpi-nda/exports/vpi-v1/` and the sidecars
  (`security_metadata.jsonl`, `template_decisions.json`, `sidecars-manifest.json`) under
  `data/interim/qa/<release dir>/`. `sidecars` re-creates the security sidecar for an existing release.
- Every command must end with exit code 0, and its JSON result must contain `"offline": {"active": true, ...}` with
  `fatal: null`. Any `FAIL: offline mode: ...` line means stop and fix the cause; do not remove `--offline` to get past it.
- `template_decisions.json` shows, per document, the content classification (`SUPPORTED` / `AMBIGUOUS` /
  `UNSUPPORTED` / `PARSING_FAILURE`) and on which pages the RIMBase (`rimbase_ddr`) rules fired. A VPI template is
  expected to be `UNSUPPORTED` or to show `match_basis: none` pages: the RIMBase rules were written on one software
  family and have not been evaluated on VPI layouts. Report those numbers; do not change rules on NDA data without
  a new design step.

## 5. What never leaves the machine, and what may be shared

Never leaves: the NDA PDFs; corpora (`data/corpora/...`), K1 releases, `chunks.jsonl`/`text/`, QA ledgers and
retrieval views; sidecars (`security_metadata.jsonl`, `template_decisions.json`, their manifest); evaluation reports
that quote text, values or page images; logs under `<corpus>/logs/` (they name files and pages).

May be shared after VPI approval: aggregate counts without text (number of documents, pages, chunks, tables, forms;
counts of `SUPPORTED` / `UNSUPPORTED` / `PARSING_FAILURE`; sensitivity tier counts; validation pass/fail), and the
`offline` block of the JSON result with paths removed.

## 6. User acceptance

Domain engineers follow the VPI UAT checklist in
[ACCEPTANCE_CRITERIA.md](ACCEPTANCE_CRITERIA.md#vpi-uat-checklist) (written by the acceptance-criteria workstream;
not copied here so that there is one checklist).

## 7. Retention and wipe

1. At the end of the engagement (or the retention date in the NDA), list what will be deleted:
   `data/corpora/vpi-nda/`, `data/corpora/vpi-nda-input/`, `data/interim/qa/<each vpi release dir>/`, any evaluation
   output folder created for VPI.
2. Delete those folders and empty the recycle bin; then check that `git status --short --ignored` no longer lists them.
3. Keep only the shared aggregate numbers of section 5.
4. Record date, operator and the deleted folder list in the engagement log (outside the repository).

## 8. Troubleshooting

| Message | Cause | Action |
|---|---|---|
| `FAIL: offline mode: corpus path ... is not git-ignored` | the folder is tracked or not covered by `.gitignore` | move the data under `data/corpora/` or `data/raw/` |
| `FAIL: offline mode: cannot confirm that ... is git-ignored` | git missing or failing | install git or fix the repository; do not continue |
| `FAIL: offline mode: missing local weights: ...` | model files or Hugging Face cache incomplete | repeat section 2 steps 2-5 |
| `OfflineViolation: offline mode: outbound ... blocked` in a traceback | some code tried to reach the network | report it; the run did not send data through this process |
| `FAIL: offline mode: network download disabled` | `models` or `add --url` under `--offline` | run downloads on the online machine only |
