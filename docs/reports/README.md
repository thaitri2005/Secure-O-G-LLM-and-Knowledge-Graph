# Reports

## Templates

- **Standard LaTeX template (required for all new reports):** [`templates/report_template.tex`](templates/report_template.tex) ([usage](templates/README.md)) — unified A4 layout, Vietnamese (`T5`) + `lmodern` typography, headers/footers, `longtable` styling, and native TikZ/PGFPlots vector figures. Replaces the legacy Markdown/Playwright PDF workflow for all new reports.

## Stint reports

One per stint, for the supervisor, in their own folder: [stints/](stints/README.md).

- **Current: [25 November to 9 December 2026](stints/STINT_REPORT_2026-12-09.tex)** ([PDF](stints/STINT_REPORT_2026-12-09.pdf)). Built from the standard LaTeX template with native TikZ/PGFPlots figures. Response to the 25 November advisor meeting: evaluation rigor, acceptance gates, calibrated judge, RBAC security by design, `demo-v3` live on Tailscale stores, and what the team needs next.
- [10 to 27 November 2026](stints/STINT_REPORT_2026-11-27.md) ([PDF](stints/STINT_REPORT_2026-11-27.pdf)): legacy Markdown/PDF format. The second build designed, built and run with the real model; coordinator and cause answers measured; expert-input path.
- [5 November 2026](stints/STINT_UPDATE_2026-11-05.md): Track B's status, in Vietnamese.

## Project report, 9 November 2026

[`PROJECT_REPORT_2026-11-09.md`](PROJECT_REPORT_2026-11-09.md), in English, for the supervisors: purpose and scope, how the project got here, the target architecture, the first build's three tracks in detail (ingestion, the GraphRAG engine with its two graphs, storage), results, roadmap and what the team needs. Diagrams are Mermaid in the text. A shared web copy is at https://claude.ai/artifact/J3cK4LfXiAfKD7J3ZSt3CE; this file is the record.

## Draft: resource plan and request, 24 November 2026

[`RESOURCE_REQUEST_2026-11-24.md`](RESOURCE_REQUEST_2026-11-24.md): everything the project needs to be developed, measured and shown, what the team has, and what it asks for: a first budget of 5 million VND (about US$190) for three months of rented cloud compute (a GPU by the hour, a small server that stays on, hosted open-weight models), on public data only. It ends with the email to anh Trường, whom Dr. Le Duy Dung said to write to for the capstone funding. A draft until the team checks it: the exchange rate is assumed, and prices are list prices found that day.

## Slides

**Current: [`slides/STATUS_2026-12-09.pptx`](slides/STATUS_2026-12-09.pptx)**: seven slides for a five-minute status talk to the advisors, with speaker notes. It starts from the engineers' problem, then shows the application, the architecture as the code runs it on 9 December (reader, stores, coordinator with four lanes, FastAPI and web app), results, what was asked on 25 November and where each item stands, and what the team needs. Every number comes from the [9 December stint report](stints/STINT_REPORT_2026-12-09.tex); change both together. Shapes are native and editable. Rebuild with `python scripts/build_status_deck.py` (images in `slides/assets/`).

[`slides/ARCHITECTURE_TODAY_2026-11-12.pdf`](slides/ARCHITECTURE_TODAY_2026-11-12.pdf): six slides, "GraphRAG Architecture Today", made in Canva after the [9 November meeting](../requirements/supervisor-meeting-2026-11-09.md) asked for two or three slides of architecture instead of long text, for the professor's review. They show the system as it was then: three parts joined by files. The diagrams of the current stint report replace them.

## Historical: progress report, 27 October 2026

**Historical snapshot (27 October 2026).** This report predates the [28 October direction](../requirements/supervisor-meeting-2026-10-28.md): GraphRAG, open models of about 7B, VLM parsing and a full application. Its "builder first, QA second" framing, OCR-engine plan and research workstream are superseded; see the [specification](../PROJECT_DESIGN.md) for the current design. The supervisor asked for lighter reporting from now on: a weekly slide plan and short group-chat updates (D-46), not reports of this length.

[Vietnamese report](KNOWLEDGE_GRAPH_BUILDER_PROGRESS_2026-10-27.md) · [PDF](KNOWLEDGE_GRAPH_BUILDER_PROGRESS_2026-10-27.pdf)

This is one unified project-status report covering ingestion, method evaluation, graph construction, prototype QA and next steps. The original report is the content baseline; status updates and new findings are incorporated into the relevant sections. Problems, evaluation limits, machine constraints and costs are consolidated with concise next steps in section 6. It keeps Vietnamese narrative and English technical terms. Six vector figures illustrate current paths, target architecture, AK-3 extraction/QA, OCR comparison, research comparisons and the next milestone alongside the detailed results. Figures distinguish implemented/prototype/planned behavior and preserve evaluation denominators.

`figures/` contains SVGs for Markdown; the PDF embeds the same diagrams as vectors. Figure data and layout are in [`scripts/render_progress_report.py`](../../scripts/render_progress_report.py). This is a documentation renderer, not part of the application runtime.

To regenerate in the existing Windows checkout, install ReportLab separately from the runtime lock, then run the renderer. It also uses the checkout's `markdown-it-py`, `pypdf` and `pypdfium2` and Windows Arial fonts:

```powershell
.\.venv\Scripts\python -m pip install --target tmp/pdf-deps --no-deps reportlab==5.1.0
.\.venv\Scripts\python scripts/render_progress_report.py --deps tmp/pdf-deps
```

The renderer writes the report PDF, SVGs and temporary page images in `tmp/report-qa/`; it verifies that report text is preserved in the PDF. Inspect every rendered page after changes. Diagram labels and source metrics must be updated together. Temporary rendering dependencies/images are not deliverables and should not be committed.
