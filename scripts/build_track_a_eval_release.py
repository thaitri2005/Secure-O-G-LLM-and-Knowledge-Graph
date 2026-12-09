"""Build a K1 release of the local PDFs that gold cases cite but the demo release lacks (WS1, design 2.6.1).

    python scripts/build_track_a_eval_release.py --gold configs/benchmarks/track_a_gold_v1.json --raw data/raw \
        --models data/interim/ocr_models [--purpose gold|rbac_holdout] [--corpus data/interim/k1-eval-corpus] \
        [--name eval-local-v1] [--out data/interim/k1-eval/eval-local-v1] [--replace] [--include-preserved]
        [--per-doc-timeout 1500] [--strict-all] [--export-only] [--manifest-out PATH] [--sidecar-out DIR]

Sources: every gold ``sources`` entry whose ``purposes`` contain ``--purpose``; for ``gold`` only those with
``in_demo_release: false``. Each PDF is looked up under ``--raw`` by its original name (``--include-preserved``: also
under ``<raw>/holdout`` by sha256) and its sha256 is checked; a missing PDF or a mismatch is fatal (exit 1, names the
file). Byte-identical sources are added once, under the lowest appendix number. Each source is processed alone,
smallest first, with a durable outcome recorded in eval_build_manifest.json. Only completed document IDs are
passed to K1. Export-only never runs add or process. The release is
copied to ``--out`` (never under ``data/interim/k1/``); an existing ``--out`` is refused unless ``--replace``, which
first backs it up to ``data/interim/backup-<name>-<UTC>/`` with a SHA256SUMS file.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from time import perf_counter

from filelock import FileLock

ROOT = Path(__file__).resolve().parents[1]
LICENSE = ["--license-id", "CC-BY-4.0", "--license-url", "https://creativecommons.org/licenses/by/4.0/"]
BUILD_MANIFEST = "eval_build_manifest.json"


class ReleaseError(Exception):
    """Fatal: exit 1 with the message (it names the file or the step)."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def appendix_number(name: str) -> int:
    match = re.search(r"_appx_(\d+)_", name)
    return int(match.group(1)) if match else 1 << 20


def select_sources(gold: dict, purpose: str, include_preserved: bool = False) -> list[tuple[str, dict]]:
    chosen = []
    for key, source in sorted(gold["sources"].items()):
        if purpose not in source.get("purposes", []):
            continue
        if purpose == "gold" and source.get("in_demo_release"):
            continue
        if not source.get("local_pdf") and not (include_preserved and source.get("url")):
            continue
        chosen.append((key, source))
    by_sha: dict[str, tuple[str, dict]] = {}
    for key, source in chosen:
        current = by_sha.get(source["sha256"])
        if current is None or appendix_number(source["original_name"]) < appendix_number(current[1]["original_name"]):
            by_sha[source["sha256"]] = (key, source)
    return sorted(by_sha.values(), key=lambda item: item[0])


def locate(raw: Path, source: dict, include_preserved: bool) -> Path:
    path = raw / source["original_name"]
    if path.is_file():
        actual = sha256_file(path)
        if actual != source["sha256"]:
            raise ReleaseError(f"{path}: sha256 {actual} differs from the gold source ({source['sha256']})")
        return path
    if include_preserved and (raw / "holdout").is_dir():
        for candidate in sorted((raw / "holdout").rglob("*.pdf")):
            if sha256_file(candidate) == source["sha256"]:
                return candidate
    raise ReleaseError(f"{path}: source PDF not found")


def corpus_command(*arguments: str) -> None:
    print("$ python -m graph_builder.corpus " + " ".join(arguments), flush=True)
    try:
        subprocess.run([sys.executable, "-m", "graph_builder.corpus", *arguments], cwd=ROOT, check=True)
    except subprocess.CalledProcessError as error:
        raise ReleaseError(f"corpus step {arguments[0]} failed with exit {error.returncode}") from error


def process_one(corpus: Path, models: Path, doc_id: str, timeout: float | None) -> None:
    """Own the subprocess until exit and terminate its tree while the root is still alive."""
    args = ("process", str(corpus), "--models", str(models), "--only", doc_id, "--retry-failed")
    print("$ python -m graph_builder.corpus " + " ".join(args), flush=True)
    command = [sys.executable, "-m", "graph_builder.corpus", *args]
    with subprocess.Popen(command, cwd=ROOT, start_new_session=os.name != "nt") as child:
        try:
            code = child.wait(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            if os.name == "nt" and child.poll() is None:
                subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"], capture_output=True, timeout=30)
            elif os.name != "nt":
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if child.poll() is None:
                child.kill()
            child.wait()
            raise
    if code:
        raise ReleaseError(f"corpus step process failed with exit {code}")


class CatalogState:
    """Check the same configuration fingerprint and artifact completeness as corpus process."""
    def __init__(self, path: Path, models: Path):
        from graph_builder.corpus.catalog import Corpus
        from graph_builder.corpus.config import fingerprint
        from graph_builder.corpus.ocr_engines import engine_fingerprint

        self.corpus = Corpus(path)
        config = self.corpus.config
        self.fingerprint = fingerprint(config, engine_fingerprint(models, config["ocr"])["models"])

    def lookup(self, doc_id: str, sha256: str) -> tuple[dict | None, bool, str | None]:
        from graph_builder.corpus.process import document_state, output_directory

        doc = next((item for item in self.corpus.documents() if item["doc_id"] == doc_id), None)
        if doc is None:
            return None, False, None
        if doc["sha256"] != sha256:
            raise ReleaseError(f"{doc_id}: catalog source SHA256 differs from the gold source")
        job = self.corpus.jobs(self.fingerprint).get(doc_id)
        state, reason = document_state(output_directory(self.corpus, doc_id, self.fingerprint), job)
        return doc, state == "completed" and bool(job and job["status"] == "done"), (job or {}).get("error") or reason


def write_manifest(path: Path, manifest: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".eval-build-", delete=False) as stream:
        staged = Path(stream.name)
        try:
            stream.write((json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode())
            stream.close()
            staged.replace(path)
        finally:
            stream.close()
            staged.unlink(missing_ok=True)


def ordered_pdfs(selected: list[tuple[str, dict]], raw: Path, include_preserved: bool) -> list[tuple[str, dict, Path, int]]:
    located = [(key, source, locate(raw, source, include_preserved)) for key, source in selected]
    return sorted(((key, source, pdf, pdf.stat().st_size) for key, source, pdf in located),
                  key=lambda item: (item[3], item[0]))


def seal_build_manifest(release: Path) -> None:
    """Include the build receipt in the evaluation copy's checksum inventory."""
    sums = release / "SHA256SUMS"
    entries = sums.read_text(encoding="utf-8").splitlines()
    entries = [entry for entry in entries if not entry.endswith(f"  {BUILD_MANIFEST}")]
    entries.append(f"{sha256_file(release / BUILD_MANIFEST)}  {BUILD_MANIFEST}")
    sums.write_text("\n".join(sorted(entries, key=lambda entry: entry.split("  ", 1)[1])) + "\n",
                    encoding="utf-8", newline="\n")


def bind_copy_sidecars(published: Path, copied: Path, folder: Path) -> None:
    """Rebind verified metadata to the copy that also contains the build receipt."""
    from graph_builder.corpus.sidecars import release_binding, verify_sidecars

    with FileLock(str(folder / ".qa.lock")):
        valid, reason, result = verify_sidecars(published, folder)
        if not valid:
            raise ReleaseError(f"published sidecars failed verification: {reason}")
        result["release"] = release_binding(copied, json.loads((copied / "manifest.json").read_bytes()))
        write_manifest(folder / "sidecars-manifest.json", result)
        valid, reason, _ = verify_sidecars(copied, folder)
        if not valid:
            raise ReleaseError(f"evaluation copy sidecars failed verification: {reason}")


def run_build(args, name: str, corpus_path: Path, out: Path) -> dict:
    gold = json.loads(args.gold.read_text(encoding="utf-8"))
    selected = select_sources(gold, args.purpose, args.include_preserved)
    if not selected:
        raise ReleaseError(f"no source has purpose {args.purpose} outside the demo release")
    pdfs = ordered_pdfs(selected, args.raw, args.include_preserved)
    if not (corpus_path / "catalog.sqlite").is_file():
        if args.export_only:
            raise ReleaseError(f"{corpus_path}: --export-only requires an existing corpus")
        corpus_command("init", str(corpus_path), "--config", str(args.config))
    state = CatalogState(corpus_path, args.models)
    journal = corpus_path / BUILD_MANIFEST
    old = json.loads(journal.read_text(encoding="utf-8")) if journal.is_file() else {}
    previous = {row["source_sha256"]: row for row in old.get("documents", [])} if old.get("fingerprint") == state.fingerprint else {}
    manifest = {"schema_version": "track_a_eval_build/1", "name": name, "purpose": args.purpose,
                "fingerprint": state.fingerprint, "corpus_config_sha256": sha256_file(corpus_path / "config.json"),
                "k1_config_sha256": sha256_file(args.k1_config), "per_doc_timeout_seconds": args.per_doc_timeout,
                "export_only": args.export_only, "documents": [], "expected_documents": len(pdfs),
                "release": None}

    def persist() -> None:
        write_manifest(journal, manifest)
        if args.manifest_out:
            write_manifest(args.manifest_out, manifest)

    complete = []
    for key, source, pdf, size in pdfs:
        digest = source["sha256"]
        doc_id = pdf.stem
        original = previous.get(digest, {})
        row = {"source_key": key, "doc_id": doc_id, "pdf_name": pdf.name, "bytes": size,
               "source_sha256": digest, "status": "error", "error_detail": None, "pages": None,
               "conversion_seconds": original.get("conversion_seconds")}
        started = perf_counter()
        try:
            doc, cached, reason = state.lookup(doc_id, digest)
            row["pages"] = (doc or {}).get("pages")
            if cached:
                row["status"] = "cached_ok"
            elif args.export_only:
                row.update(status=original.get("status") if original.get("status") in ("timeout", "error") else "error",
                           error_detail=original.get("error_detail") or f"incomplete cached conversion ({reason})")
            else:
                if doc is None:
                    corpus_command("add", str(corpus_path), str(pdf), "--doc-id", doc_id, *LICENSE)
                    doc, _, _ = state.lookup(doc_id, digest)
                    if doc is None:
                        raise ReleaseError("source was not registered by corpus add")
                    row["pages"] = doc.get("pages")
                process_one(corpus_path, args.models, doc_id, args.per_doc_timeout or None)
                if not state.lookup(doc_id, digest)[1]:
                    raise ReleaseError("corpus process finished without a verified completed artifact")
                row["status"] = "ok"
        except subprocess.TimeoutExpired as error:
            row.update(status="timeout", error_detail=f"per-document deadline of {error.timeout:g} s exceeded")
        except (ReleaseError, OSError, subprocess.SubprocessError) as error:
            row["error_detail"] = str(error)
        row["elapsed_seconds"] = round(perf_counter() - started, 3)
        if row["status"] == "ok" or (not args.export_only and row["status"] in ("timeout", "error")):
            row["conversion_seconds"] = row["elapsed_seconds"]
        if row["status"] in ("ok", "cached_ok"):
            complete.append(doc_id)
        manifest["documents"].append(row)
        manifest["completed_documents"] = len(complete)
        persist()
        print(f"{key}: {row['status']} in {row['elapsed_seconds']:.3f} s"
              + (f" ({row['error_detail']})" if row["error_detail"] else ""), flush=True)

    if not complete or (args.strict_all and len(complete) != len(pdfs)):
        raise ReleaseError(f"{len(complete)}/{len(pdfs)} documents complete; see {journal}")
    sidecar_args = ("--sidecar-out", str(args.sidecar_out)) if args.sidecar_out else ()
    corpus_command("k1", str(corpus_path), "--name", name, "--models", str(args.models),
                   "--k1-config", str(args.k1_config), *sidecar_args, "--only", *complete)
    from graph_builder.publication import current_release

    release = current_release(corpus_path / "exports" / name)
    manifest["release"] = release.name
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{name}-", dir=out.parent) as temporary:
        destination = Path(temporary)
        staged = destination / "release"
        shutil.copytree(release, staged)
        write_manifest(staged / journal.name, manifest)
        seal_build_manifest(staged)
        if out.exists():
            print(f"backup {backup(out, name)}", flush=True)
            previous_out = destination / "previous"
            out.rename(previous_out)
            try:
                staged.rename(out)
            except BaseException:
                previous_out.rename(out)
                raise
        else:
            staged.rename(out)
    if args.sidecar_out:
        bind_copy_sidecars(release, out, args.sidecar_out)
    persist()
    return {"release": str(release), "out": str(out),
            "sources": [row["source_key"] for row in manifest["documents"] if row["doc_id"] in complete]}


def backup(out: Path, name: str) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = ROOT / "data/interim" / f"backup-{name}-{stamp}"
    shutil.copytree(out, target)
    lines = [f"{sha256_file(p)}  {p.relative_to(target).as_posix()}" for p in sorted(target.rglob("*")) if p.is_file()]
    (target / "BACKUP_SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return target


def inside(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gold", type=Path, default=ROOT / "configs/benchmarks/track_a_gold_v1.json")
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--purpose", choices=["gold", "rbac_holdout"], default="gold")
    parser.add_argument("--corpus", type=Path, default=None)
    parser.add_argument("--name", default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--config", type=Path, default=ROOT / "configs/corpus/candidates/demo_corpus.json")
    parser.add_argument("--k1-config", type=Path, default=ROOT / "configs/corpus/k1.json")
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--include-preserved", action="store_true")
    parser.add_argument("--per-doc-timeout", type=float, default=1500, help="seconds, or 0 to disable")
    parser.add_argument("--export-only", action="store_true")
    parser.add_argument("--strict-all", action="store_true")
    parser.add_argument("--manifest-out", type=Path)
    parser.add_argument("--sidecar-out", type=Path)
    args = parser.parse_args(argv)
    name = args.name or ("eval-local-v1" if args.purpose == "gold" else "rbac-holdout-v1")
    corpus_path = args.corpus or ROOT / ("data/interim/k1-eval-corpus" if args.purpose == "gold"
                                         else "data/interim/k1-eval-rbac-corpus")
    out = args.out or ROOT / "data/interim/k1-eval" / name
    try:
        import math

        if not math.isfinite(args.per_doc_timeout) or args.per_doc_timeout < 0:
            raise ReleaseError("--per-doc-timeout must be a finite nonnegative number")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
            raise ReleaseError("invalid export name")
        protected = (ROOT / "data/interim/k1", ROOT / "data/interim/k1-baseline-f2d7097")
        for path in (out, corpus_path, args.manifest_out, args.sidecar_out):
            if path is not None and any(inside(path, item) or inside(item, path) for item in protected):
                raise ReleaseError(f"{path}: eval releases must not be written under data/interim/k1/ or the frozen baseline")
        if inside(out, corpus_path) or inside(corpus_path, out):
            raise ReleaseError("corpus and release output directories must be separate")
        if args.sidecar_out and (inside(args.sidecar_out, out) or inside(out, args.sidecar_out)):
            raise ReleaseError("sidecar and release output directories must be separate")
        if args.manifest_out and any(inside(args.manifest_out, folder) for folder in (out, corpus_path)):
            raise ReleaseError("--manifest-out must be outside the corpus and release directories")
        if out.exists() and not args.replace:
            raise ReleaseError(f"{out}: exists; pass --replace to back it up and overwrite")
        lock = FileLock(str(corpus_path.with_name(f".{corpus_path.name}.eval-build.lock")), timeout=0)
        with lock:
            print(json.dumps(run_build(args, name, corpus_path, out)), flush=True)
        return 0
    except (ReleaseError, OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
