"""Read-only licence audit of the packages and model files Track A uses (WS5, design 6).

    python scripts/audit_track_a_licenses.py [--out data/interim/licenses/track_a_licenses.json]
        [--lock requirements.lock.txt] [--models data/interim/ocr_models] [--hf-cache DIR]

Run it with the interpreter that builds K1 releases (the docling venv): ``importlib.metadata`` then sees every
distribution that interpreter can import, in import order (its own venv, the main ``.venv`` added by a ``.pth`` file,
and the system site-packages). For each package of ``PACKAGES`` the report gives the installed version, where the
first (imported) copy lives, other copies, the licence read from the metadata (``License-Expression``, ``License``,
``Classifier: License ::``) and the pin in the lock file. A missing package is ``NOT INSTALLED``; a package without
licence metadata is ``UNKNOWN``. Flags: ``version_differs_from_lock``, ``not_in_lock``, ``multiple_copies``,
``copyleft_licence`` (a review flag, not a legal finding).

Model files: every file under ``--models`` (sha256 and size). VietOCR's licence is the one written in the comment of
``src/graph_builder/corpus/ocr_engines.py`` (cited as such); other OCR files have no local licence metadata and are
``UNKNOWN``. Docling weights: the ``license:`` front matter of the model card in the local Hugging Face cache, else
``UNKNOWN``. Nothing is downloaded, installed or changed; the JSON goes to stdout and to ``--out``.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import site
import sys

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = "track_a_licenses/1"
PACKAGES = ("docling", "docling-core", "docling-ibm-models", "docling-parse", "docling-slim", "pypdfium2", "rapidocr",
            "rapidocr-onnxruntime", "onnxruntime", "PyMuPDF", "pymupdf-layout", "pymupdf4llm", "pdfplumber", "camelot-py", "easyocr", "vietocr", "torch",
            "torchvision", "transformers", "huggingface-hub", "opencv-python", "opencv-python-headless", "pypdf",
            "jsonschema", "filelock")
# pymupdf-layout and pymupdf4llm are listed because PyMuPDF 2.0 requires them (docs/components/dependencies.md).
# Top-level import name, to report which copy the interpreter would import (find_spec does not run the package).
IMPORT_NAMES = {"docling": "docling", "docling-core": "docling_core", "docling-ibm-models": "docling_ibm_models",
                "docling-parse": "docling_parse", "pypdfium2": "pypdfium2", "rapidocr": "rapidocr",
                "rapidocr-onnxruntime": "rapidocr_onnxruntime", "onnxruntime": "onnxruntime", "PyMuPDF": "pymupdf",
                "pdfplumber": "pdfplumber", "camelot-py": "camelot", "easyocr": "easyocr", "vietocr": "vietocr",
                "torch": "torch", "torchvision": "torchvision", "transformers": "transformers",
                "huggingface-hub": "huggingface_hub", "opencv-python": "cv2", "opencv-python-headless": "cv2",
                "pypdf": "pypdf", "jsonschema": "jsonschema", "filelock": "filelock"}
COPYLEFT = re.compile(r"\b(?:A|L)?GPL\b|affero|general public licen[cs]e", re.IGNORECASE)
SHORT_LICENSE = 100
OCR_ENGINES_SOURCE = ROOT / "src/graph_builder/corpus/ocr_engines.py"
VIETOCR_COMMENT = re.compile(r"#.*VietOCR.*\((?P<licence>[A-Za-z0-9.+-]+),\s*(?P<url>https?://[^)\s]+)\)")
DOCLING_REPOS = ("models--docling-project--", "models--ds4sd--")


def normalize(name: str) -> str:
    """PEP 503 name normalization, so `PyMuPDF`, `pymupdf` and `py_mu_pdf` compare equal."""
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_lock(text: str) -> dict[str, dict]:
    """Pins of a requirements lock file: `name==version` with optional `; marker` and `# comment`."""
    pins = {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split(" #", 1)[0].strip()
        if not line or line.startswith(("#", "-")):
            continue
        requirement, _, marker = line.partition(";")
        match = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*(==|===|>=|<=|~=|!=|>|<)?\s*(\S+)?",
                             requirement.strip())
        if not match:
            continue
        name, operator, value = match.groups()
        pins[normalize(name)] = {"name": name, "line": number, "version": value if operator in ("==", "===") else None,
                                 "specifier": f"{operator}{value}" if operator else None,
                                 "marker": marker.strip() or None}
    return pins


def licence_of(metadata) -> dict:
    """Licence fields of one distribution and a summary picked in the order expression, short text, classifiers."""
    expression = (metadata.get("License-Expression") or "").strip() or None
    text = (metadata.get("License") or "").strip() or None
    classifiers = sorted(c for c in (metadata.get_all("Classifier") or []) if c.startswith("License ::"))
    if text and text.upper() == "UNKNOWN":
        text = None
    short = text if text and "\n" not in text and len(text) <= SHORT_LICENSE else None
    if expression:
        summary, source = expression, "License-Expression"
    elif short:
        summary, source = short, "License"
    elif classifiers:
        summary, source = "; ".join(c.split("::")[-1].strip() for c in classifiers), "Classifier"
    elif text:
        summary, source = text.splitlines()[0].strip()[:SHORT_LICENSE], "License (first line of a long text)"
    else:
        summary, source = "UNKNOWN", None
    return {"licence": summary, "licence_source": source, "license_expression": expression,
            "license_field": short if short else (f"<long text, {len(text)} characters>" if text else None),
            "license_classifiers": classifiers}


def display_path(path: Path) -> str:
    """Repository-relative path when inside the repository, else the path with the home folder shown as `~`."""
    path = Path(path).resolve()
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        pass
    try:
        return "~/" + path.relative_to(Path.home().resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def location_kind(path: Path, *, repo: Path = ROOT, prefix: str = sys.prefix, base_prefix: str = sys.base_prefix,
                  user_site: str | None = None) -> str:
    """Which of the interpreter's site-packages layers a distribution comes from."""
    path = Path(path).resolve()

    def under(root) -> bool:
        return bool(root) and path.is_relative_to(Path(root).resolve())

    if under(repo / ".venv"):
        return "main .venv"
    if Path(prefix).resolve() != Path(base_prefix).resolve() and under(prefix):
        return "interpreter venv"
    if user_site and under(user_site):
        return "user site-packages"
    if under(base_prefix):
        return "system Python site-packages"
    return "other"


def installed(distributions) -> dict[str, list]:
    """Distributions grouped by normalized name, in import order (the first one is the one imported)."""
    grouped = defaultdict(list)
    for dist in distributions:
        name = dist.metadata.get("Name")
        if name:
            grouped[normalize(name)].append(dist)
    return grouped


def package_rows(names, distributions, pins, *, kind=location_kind, find_spec=importlib.util.find_spec) -> list[dict]:
    grouped = installed(distributions)
    rows = []
    for name in names:
        pin = pins.get(normalize(name))
        copies = grouped.get(normalize(name), [])
        row = {"package": name, "lock_pin": pin["version"] if pin else None,
               "lock_specifier": pin["specifier"] if pin else None, "lock_line": pin["line"] if pin else None}
        flags = [] if pin else ["not_in_lock"]
        if not copies:
            row.update(status="NOT INSTALLED", version=None, location=None, location_kind=None, licence="UNKNOWN",
                       licence_source=None, other_copies=[], import_location_kind=None)
            rows.append(dict(row, flags=flags))
            continue
        first, *others = copies
        where = Path(str(first.locate_file("")))
        row.update(status="installed", version=first.version, location=display_path(where),
                   location_kind=kind(where), **licence_of(first.metadata),
                   other_copies=[{"version": d.version, "location": display_path(Path(str(d.locate_file("")))),
                                  "location_kind": kind(Path(str(d.locate_file(""))))} for d in others])
        module = IMPORT_NAMES.get(name)
        spec = None
        if module:
            try:
                spec = find_spec(module)
            except (ImportError, ValueError):
                spec = None
        origin = getattr(spec, "origin", None) if spec else None
        row["import_name"] = module
        row["import_location_kind"] = kind(Path(origin)) if origin else None
        if pin and pin["version"] and pin["version"] != first.version:
            flags.append("version_differs_from_lock")
        if others:
            flags.append("multiple_copies")
        licence_text = " ".join([row["licence"], *row["license_classifiers"]])
        if COPYLEFT.search(licence_text):
            flags.append("copyleft_licence")
        rows.append(dict(row, flags=flags))
    return rows


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def vietocr_comment(source: str, relative: str) -> dict:
    """The licence written next to the pinned VietOCR files in ocr_engines.py; UNKNOWN when the comment is absent."""
    for number, line in enumerate(source.splitlines(), 1):
        match = VIETOCR_COMMENT.search(line)
        if match:
            return {"licence": match["licence"], "licence_source": f"code comment {relative}:{number} (not package metadata)",
                    "licence_url": match["url"]}
    return {"licence": "UNKNOWN", "licence_source": None, "licence_url": None}


def ocr_model_rows(models: Path, comment: dict, pinned: dict[str, str]) -> list[dict]:
    """Every file under the OCR model folder with its engine, digest and licence evidence."""
    if not models.is_dir():
        return [{"path": display_path(models), "status": "NOT FOUND", "licence": "UNKNOWN"}]
    rows = []
    for path in sorted(p for p in models.rglob("*") if p.is_file()):
        relative = path.relative_to(models).as_posix()
        folder = relative.split("/")[0] if "/" in relative else ""
        digest = file_sha256(path)
        row = {"path": display_path(path), "bytes": path.stat().st_size, "sha256": digest}
        if folder.lower() == "vietocr":
            row.update(engine="vietocr", **comment)
            if path.name in pinned:
                row["matches_pinned_sha256"] = pinned[path.name] == digest
        elif folder.lower() == "rapidocr":
            row.update(engine="rapidocr (PP-OCR files)", licence="UNKNOWN", licence_source=None,
                       reason="no licence metadata stored next to the model files")
        elif not folder and path.suffix == ".pth":
            row.update(engine="easyocr", licence="UNKNOWN", licence_source=None,
                       reason="no licence metadata stored next to the model files")
        else:
            row.update(engine="unknown", licence="UNKNOWN", licence_source=None, reason="file not used by a known engine")
        rows.append(row)
    return rows


def front_matter_licence(readme: Path) -> str | None:
    """`license:` value of the YAML front matter of a Hugging Face model card."""
    lines = readme.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            return None
        key, _, value = line.partition(":")
        if key.strip().lower() == "license" and value.strip():
            return value.strip().strip("'\"")
    return None


def default_hf_cache() -> Path:
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"])
    if os.environ.get("HF_HOME"):
        return Path(os.environ["HF_HOME"]) / "hub"
    return Path.home() / ".cache/huggingface/hub"


def docling_weight_rows(cache: Path) -> list[dict]:
    """Docling model repositories in the local Hugging Face cache, one row per snapshot."""
    repos = sorted(p for p in cache.glob("models--*") if p.is_dir() and p.name.startswith(DOCLING_REPOS)) \
        if cache.is_dir() else []
    if not repos:
        return [{"repository": None, "cache": display_path(cache), "status": "NOT FOUND", "licence": "UNKNOWN",
                 "reason": "no Docling model repository in the local Hugging Face cache"}]
    rows = []
    for repo in repos:
        name = repo.name.removeprefix("models--").replace("--", "/")
        snapshots = sorted(p for p in (repo / "snapshots").glob("*") if p.is_dir())
        refs = {p.name: p.read_text(encoding="utf-8").strip() for p in sorted((repo / "refs").glob("*")) if p.is_file()}
        for snapshot in snapshots or [None]:
            row = {"repository": name, "cache": display_path(repo), "refs": refs}
            if snapshot is None:
                rows.append(dict(row, status="NO SNAPSHOT", licence="UNKNOWN", reason="no snapshot folder"))
                continue
            readme = snapshot / "README.md"
            licence = front_matter_licence(readme) if readme.is_file() else None
            weights = sorted(p for p in snapshot.rglob("*") if p.is_file() and p.suffix in (".safetensors", ".pt", ".pth",
                                                                                             ".bin", ".onnx"))
            rows.append(dict(row, revision=snapshot.name, status="found", licence=licence or "UNKNOWN",
                             licence_source="model card front matter in the local cache (not checked upstream)"
                             if licence else None,
                             reason=None if licence else "no license front matter in the cached model card",
                             weights=[{"file": p.relative_to(snapshot).as_posix(), "bytes": p.stat().st_size}
                                      for p in weights]))
    return rows


def audit(lock: Path, models: Path, hf_cache: Path) -> dict:
    pins = parse_lock(lock.read_text(encoding="utf-8")) if lock.is_file() else {}
    source = OCR_ENGINES_SOURCE.read_text(encoding="utf-8") if OCR_ENGINES_SOURCE.is_file() else ""
    comment = vietocr_comment(source, display_path(OCR_ENGINES_SOURCE))
    pinned = {}
    if source:
        sys.path.insert(0, str(ROOT / "src"))
        from graph_builder.corpus.ocr_engines import VIETOCR_FILES  # stdlib-only module

        pinned = {name: digest for name, (_, digest) in VIETOCR_FILES.items()}
    user_site = site.getusersitepackages() if hasattr(site, "getusersitepackages") else None

    def kind(path):
        return location_kind(path, user_site=user_site)

    return {
        "schema_version": SCHEMA_VERSION,
        "interpreter": {"python": platform.python_version(), "prefix": display_path(Path(sys.prefix)),
                        "base_prefix": display_path(Path(sys.base_prefix)), "platform": sys.platform},
        "lock_file": {"path": display_path(lock), "present": lock.is_file(),
                      "sha256": file_sha256(lock) if lock.is_file() else None, "pins": len(pins)},
        "packages": package_rows(PACKAGES, importlib.metadata.distributions(), pins, kind=kind),
        "ocr_models": ocr_model_rows(models, comment, pinned),
        "docling_weights": docling_weight_rows(hf_cache),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "data/interim/licenses/track_a_licenses.json")
    parser.add_argument("--lock", type=Path, default=ROOT / "requirements.lock.txt")
    parser.add_argument("--models", type=Path, default=ROOT / "data/interim/ocr_models")
    parser.add_argument("--hf-cache", type=Path, default=None)
    args = parser.parse_args(argv)
    report = audit(args.lock, args.models, args.hf_cache or default_hf_cache())
    text = json.dumps(report, indent=2, ensure_ascii=True) + "\n"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
