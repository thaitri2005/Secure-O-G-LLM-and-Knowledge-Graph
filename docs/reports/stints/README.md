# Stint reports

One report per stint of one to two weeks: what was asked, what was done and by whom, how the system works now, what was learned, what is weak, and what the team needs. Written for the supervisor, with diagrams and one question walked through the system ([9 November meeting](../../requirements/supervisor-meeting-2026-11-09.md), §6).

| Stint | Report | State | Language |
|---|---|---|---|
| 25 November to 9 December 2026 | [STINT_REPORT_2026-12-09.tex](STINT_REPORT_2026-12-09.tex) · [PDF](STINT_REPORT_2026-12-09.pdf): response to the 25 November advisor meeting — evaluation rigor, acceptance gates, calibrated judge, RBAC security by design, `demo-v3` live on Tailscale stores | **Draft** | English (LaTeX) |
| 10 to 27 November 2026 | [STINT_REPORT_2026-11-27.md](STINT_REPORT_2026-11-27.md) · [PDF](STINT_REPORT_2026-11-27.pdf): the second build designed, built and run with the real model; the coordinator and the answers about causes measured; the path for an expert's input | Sent | English |
| 30 October to 5 November 2026 | [STINT_UPDATE_2026-11-05.md](STINT_UPDATE_2026-11-05.md): Track B's status for the supervisor, E23 to E29 | Sent | Vietnamese |

## Building a report and its PDF (current standard: LaTeX)

All new stint reports are authored in LaTeX from [`../templates/report_template.tex`](../templates/report_template.tex) ([usage](../templates/README.md)), using native TikZ/PGFPlots vector figures instead of external SVGs:

```powershell
cd docs/reports/stints
pdflatex -interaction=nonstopmode -halt-on-error STINT_REPORT_2026-12-09.tex
pdflatex -interaction=nonstopmode -halt-on-error STINT_REPORT_2026-12-09.tex
```

- Keep the template preamble (`geometry`, `fancyhdr`, `titlesec`, `lmodern`, `T5` Vietnamese support, `tikz`/`pgfplots` styles, `xurl` `\code{...}` wrapping) unchanged so all team reports look identical.
- Commit the `.tex` source and compiled `.pdf` together, and do not commit `.aux`, `.log`, or `.out` build artifacts.
- **Legacy reports (through 27 November 2026):** older `.md` stint reports used `scripts/stint_figures.py` + `scripts/render_stint_report.py` (Chromium/Edge headless print) and are kept as historical records only.

## Writing the next one

- Copy `docs/reports/templates/report_template.tex` to `STINT_REPORT_<date of the stint's last day>.tex` and add a row above. Start it as a draft and say so in the header metadata.
- Write in the third person: "the team", "anh Tuấn asked". No "you", "I" or "we".
- Keep it short: about 3,500 words; a table or a figure before a paragraph.
- Say what each person built, in words a reader outside the team understands. Link to the logs and experiment records for the detail.
- Explain how the system works with a diagram, not a list of module names.
- State the weak points plainly, and what is not done.
- Every number names what it was measured on. Questions written by the team are never called an evaluation.
- English unless Tri asks for Vietnamese; Vietnamese reports keep technical terms in English.

Other reports stay one level up, in [`docs/reports/`](../README.md): the project report, the resource request, slides, and the historical progress report.
