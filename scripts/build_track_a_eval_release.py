"""Build a K1 release of the local PDFs that gold cases cite but the demo release lacks (WS1, design 2.6.1).

    python scripts/build_track_a_eval_release.py --gold configs/benchmarks/track_a_gold_v1.json --raw data/raw \
        --models data/interim/ocr_models [--purpose gold|rbac_holdout] [--corpus data/interim/k1-eval-corpus] \
        [--name eval-local-v1] [--out data/interim/k1-eval/eval-local-v1] [--replace] [--include-preserved]

Sources: every gold ``sources`` entry whose ``purposes`` contain ``--purpose``; for ``gold`` only those with
``in_demo_release: false``. Each PDF is looked up under ``--raw`` by its original name (``--include-preserved``: also
under ``<raw>/holdout`` by sha256) and its sha256 is checked; a missing PDF or a mismatch is fatal (exit 1, names the
file). Byte-identical sources are added once, under the lowest appendix number. The corpus commands (init, add,
process, k1 with ``configs/corpus/k1.json``) run as subprocesses, as in ``build_k1_demo_release.py``. The release is
copied to ``--out`` (never under ``data/interim/k1/``); an existing ``--out`` is refused unless ``--replace``, which
first backs it up to ``data/interim/backup-<name>-<UTC>/`` with a SHA256SUMS file.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LICENSE = ["--license-id", "CC-BY-4.0", "--license-url", "https://creativecommons.org/licenses/by/4.0/"]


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
    args = parser.parse_args(argv)
    name = args.name or ("eval-local-v1" if args.purpose == "gold" else "rbac-holdout-v1")
    corpus_path = args.corpus or ROOT / ("data/interim/k1-eval-corpus" if args.purpose == "gold"
                                         else "data/interim/k1-eval-rbac-corpus")
    out = args.out or ROOT / "data/interim/k1-eval" / name
    try:
        if inside(out, ROOT / "data/interim/k1"):
            raise ReleaseError(f"{out}: eval releases must not be written under data/interim/k1/")
        if out.exists() and not args.replace:
            raise ReleaseError(f"{out}: exists; pass --replace to back it up and overwrite")
        gold = json.loads(args.gold.read_text(encoding="utf-8"))
        selected = select_sources(gold, args.purpose, args.include_preserved)
        if not selected:
            raise ReleaseError(f"no source has purpose {args.purpose} outside the demo release")
        pdfs = [(key, locate(args.raw, source, args.include_preserved)) for key, source in selected]
        corpus = str(corpus_path)
        if not (corpus_path / "catalog.sqlite").is_file():
            corpus_command("init", corpus, "--config", str(args.config))
        for _key, pdf in pdfs:
            corpus_command("add", corpus, str(pdf), "--doc-id", pdf.stem, *LICENSE)
        corpus_command("process", corpus, "--models", str(args.models))
        corpus_command("k1", corpus, "--name", name, "--models", str(args.models), "--k1-config", str(args.k1_config))
        from graph_builder.publication import current_release

        release = current_release(corpus_path / "exports" / name)
        if out.exists():
            print(f"backup {backup(out, name)}", flush=True)
            shutil.rmtree(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(release, out)
        print(json.dumps({"release": str(release), "out": str(out), "sources": [k for k, _ in pdfs]}), flush=True)
        return 0
    except ReleaseError as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
