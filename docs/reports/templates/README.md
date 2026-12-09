# Standard LaTeX Report Template

Use [`report_template.tex`](report_template.tex) as the single LaTeX base for all team reports (`docs/reports/`) so typography, margins, headers, footers, tables (`longtable` + `booktabs`), and captions stay consistent across tracks.

## Quick usage

1. Copy `docs/reports/templates/report_template.tex` to your target report `.tex` file (e.g., `docs/reports/<REPORT_NAME>.tex`).
2. Update the seven metadata macros at the top (`\ProjectName`, `\ReportTitle`, `\ReportSubtitle`, `\ReportPeriod`, `\ReportDate`, `\ReportDescription`, `\FooterLabel`).
3. Keep the preamble (`geometry`, `fancyhdr`, `titlesec`, `lmodern`, `T5` Vietnamese support, `tikz`/`pgfplots` styles) unchanged. Prefer native TikZ/PGFPlots over raster or external SVG diagrams.
4. Compile to PDF with `pdflatex` (run twice so `lastpage` and `longtable` column widths settle):

```powershell
pdflatex -interaction=nonstopmode -halt-on-error <REPORT_NAME>.tex
pdflatex -interaction=nonstopmode -halt-on-error <REPORT_NAME>.tex
```
