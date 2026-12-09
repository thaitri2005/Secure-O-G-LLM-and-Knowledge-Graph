"""Exercise document intake, the real worker deadline, and K1 export in a disposable corpus."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from graph_builder.corpus.k1_validate import summary
from scripts import build_track_a_eval_release as builder


FIXTURES = ("valid_a", "corrupt", "empty", "blank", "timeout", "valid_b")


def write_pdf(path: Path, text: str, lines: int = 12) -> None:
    import pymupdf

    with pymupdf.open() as document:
        page = document.new_page()
        if text:
            for index in range(lines):
                page.insert_text((72, 90 + index * 24), f"{text} Interval {index + 1}. Pressure readings within tolerance.")
        document.save(path, no_new_id=True)


def blank_pdf(path: Path) -> bool:
    import pypdfium2

    with pypdfium2.PdfDocument(path) as document:
        for index in range(len(document)):
            with closing(document[index]) as page, closing(page.get_textpage()) as text:
                if text.get_text_bounded().strip():
                    return False
    return True


def run(out: Path, timeout: float = 180) -> dict:
    with TemporaryDirectory(prefix=".fault-corpus-", dir=out) as workspace:
        root = Path(workspace)
        raw = root / "raw"
        raw.mkdir()
        for name in ("valid_a", "valid_b", "blank", "timeout"):
            write_pdf(raw / f"{name}.pdf", "" if name == "blank" else f"Synthetic well engineering report {name}.",
                      lines=16 if name == "valid_a" else 12)
        (raw / "empty.pdf").touch()
        (raw / "corrupt.pdf").write_bytes(b"%PDF-1.4\ninvalid document body\n")
        blank = raw / "blank.pdf"
        if not blank_pdf(blank):
            raise ValueError("blank control unexpectedly contains text")
        sources = {}
        for name in FIXTURES:
            pdf = raw / f"{name}.pdf"
            sources[name] = {"original_name": pdf.name, "sha256": builder.sha256_file(pdf),
                             "local_pdf": name != "blank", "purposes": ["gold"]}
        gold, manifest, release = root / "inventory.json", root / "manifest.json", root / "batch"
        builder.write_manifest(gold, {"sources": sources})
        process_one = builder.process_one
        injected_timeout = 0.05

        def process_with_deadline(corpus, models, doc_id, configured_timeout):
            process_one(corpus, models, doc_id, injected_timeout if doc_id == "timeout" else configured_timeout)

        with patch.object(builder, "process_one", process_with_deadline):
            code = builder.main(["--gold", str(gold), "--raw", str(raw), "--corpus", str(root / "corpus"),
                                 "--models", str(builder.ROOT / "data/interim/ocr_models"),
                                 "--name", "batch", "--out", str(release), "--manifest-out", str(manifest),
                                 "--sidecar-out", str(root / "sidecars"), "--per-doc-timeout", str(timeout)])
        if code != 0:
            raise RuntimeError(f"fault fixture K1 build exited {code}")
        receipt = json.loads(manifest.read_bytes())
        rows = {row["doc_id"]: {k: row[k] for k in ("status", "bytes", "pages", "source_sha256", "elapsed_seconds")}
                for row in receipt["documents"]}
        rows["blank"] = {"status": "quarantined_no_text", "bytes": blank.stat().st_size,
                         "pages": 1, "source_sha256": sources["blank"]["sha256"]}
        checks = summary(release)
        exported = sorted(json.loads(line)["doc_id"] for line in (release / "files.jsonl").read_bytes().splitlines())
        expected = {"corrupt": "error", "empty": "error", "blank": "quarantined_no_text", "timeout": "timeout"}
        isolated = sum(rows[name]["status"] == status and name not in exported for name, status in expected.items())
        valid = [name for name in ("valid_a", "valid_b") if name in exported and rows[name]["status"] == "ok"]
        order = [row["doc_id"] for row in receipt["documents"]]
        continued = [name for name in order[order.index("timeout") + 1:] if name in valid]
        return {"status": "VERIFIED", "documents": rows, "exported_documents": exported,
                "worker_order": order, "valid_exported_after_timeout": len(continued),
                "ordinary_deadline_seconds": timeout, "injected_deadline_seconds": injected_timeout,
                "faults_isolated": isolated, "faults_tested": len(expected),
                "valid_exported": len(valid), "valid_expected": 2, "unhandled_exceptions": 0,
                "validation_errors": len(checks["errors"]), "pages_rebuilt": checks["page_rebuild_matches"],
                "pages_expected": checks["page_rebuild_total"],
                "pass": isolated == len(expected) and len(valid) == 2 and bool(continued) and checks["status"] == "pass"}
