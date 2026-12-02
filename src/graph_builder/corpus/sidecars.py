"""Versioned sidecar files written next to the QA ledger of a K1 release, outside the release itself.

A K1 release is immutable and every file in it is listed in ``SHA256SUMS``, so per-record metadata that is not part of
the K1 v1 schemas (RBAC labels, provenance caveats, template decisions) is written to a separate folder, by default
``data/interim/qa/<release dir name>/`` (the ``qa`` default for the same release). ``sidecars-manifest.json`` binds the
folder to one release (``sha256(SHA256SUMS)`` and ``manifest.json`` identity) and lists the sha256 and row count of
every data file. It is written last; a data file without a valid manifest is never used.

Emitters are registered by one JSON file each under ``configs/corpus/sidecar_emitters/`` (addendum B-1) and called as
``fn(ctx) -> EmitterOutput``. Consumers use :func:`verify_sidecars` / :func:`load_verified_sidecars` (fail closed).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import importlib
import json
import logging
import os
from pathlib import Path
import shutil
from typing import Any, Callable, Mapping

REPO = Path(__file__).resolve().parents[3]
DEFAULT_SIDECAR_CONFIG = REPO / "configs/corpus/sidecars.json"
EMITTER_SCHEMA = REPO / "configs/corpus/sidecar_schemas/sidecar_emitter.schema.json"
DEFAULT_MANIFEST_SCHEMA = REPO / "configs/corpus/sidecar_schemas/sidecars_manifest.schema.json"
DEFAULT_OUT_ROOT = Path("data/interim/qa")
CONFIG_SCHEMA_VERSION = "sidecars-config/1"
MANIFEST_SCHEMA_VERSION = "k1-sidecars/1"
MANIFEST_NAME = "sidecars-manifest.json"
GENERATOR = {"module": "graph_builder.corpus.sidecars", "version": 1}
CONFIG_KEYS = {"schema_version", "emitters_dir", "required_emitters", "manifest_schema"}
GROUPS = ("files", "pages", "parents", "tables", "forms", "chunks")
PATHS = ("k1", "standalone")
ID_KEYS = {"file_id": "files", "chunk_id": "chunks", "table_id": "tables", "form_id": "forms", "parent_id": "parents"}

log = logging.getLogger(__name__)


class SidecarError(ValueError):
    """A failure that stops the sidecar write; ``code`` is machine-readable, the message is the detail."""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class EmitterOutput:
    rows: list | None = None
    obj: Any = None
    counts: dict = field(default_factory=dict)
    inputs: dict = field(default_factory=dict)


@dataclass
class EmitterContext:
    release: dict
    binding: dict
    corpus: Any
    export_findings: dict | None
    spec: dict
    config: Any
    config_path: Path | None
    path: str
    source_pdf: Callable[[str], tuple[Path | None, str]]


# ---------------------------------------------------------------------------------------------------- helpers


def dumps_row(value: Any) -> str:
    """One JSONL line, the serialisation of ``k1_export.dumps``: sorted keys, compact, UTF-8, LF."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"


def dumps_document(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def lf_sha256(path: Path) -> str:
    """sha256 of a text file with CRLF/CR normalised to LF (the git checkout line ending does not matter)."""
    data = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return sha256_bytes(data)


def resolve(path: str | Path) -> Path:
    """Repo-relative config paths resolve against the repository root; absolute paths stay as they are."""
    return (REPO / Path(path)).resolve()


def config_key(path: Path, anchor: Path) -> str:
    """Stable, non-absolute name of a config file for the manifest ``configs`` block."""
    path = path.resolve()
    for root in (REPO, anchor):
        try:
            return path.relative_to(root.resolve()).as_posix()
        except ValueError:
            continue
    return path.as_posix()


def _validator(schema_path: Path):
    import jsonschema

    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


def _first_error(validator, value: Any) -> str | None:
    errors = sorted(validator.iter_errors(value), key=lambda e: (list(e.absolute_path), e.message))
    if not errors:
        return None
    error = errors[0]
    where = "/".join(str(p) for p in error.absolute_path) or "<root>"
    return f"{where}: {error.message}"


# ---------------------------------------------------------------------------------------------------- release


def release_binding(release_dir: Path, manifest: Mapping) -> dict:
    """The block that ties sidecars to one release; same names and meaning as the QA ledger ``link``."""
    sums = release_dir / "SHA256SUMS"
    return {"release_dir_name": release_dir.name, "sha256sums_sha256": sha256_file(sums),
            "manifest_identity": manifest.get("identity"), "corpus_fingerprint": manifest.get("corpus_fingerprint"),
            "manifest_schema_version": manifest.get("schema_version")}


def load_release(release_dir: Path) -> dict:
    """Read the manifest and the six row groups, after checking their bytes against ``SHA256SUMS``."""
    release_dir = Path(release_dir)
    sums = release_dir / "SHA256SUMS"
    if not (release_dir / "manifest.json").is_file() or not sums.is_file():
        raise SidecarError("release_invalid", f"not a K1 release directory (manifest.json or SHA256SUMS missing): {release_dir.name}")
    listed = {}
    for line in sums.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split("  ", 1)
            listed[name] = digest
    data = {}
    for name in ("manifest.json",) + tuple(f"{group}.jsonl" for group in GROUPS):
        path = release_dir / name
        if name not in listed or not path.is_file():
            raise SidecarError("release_invalid", f"{name} missing from the release or from SHA256SUMS")
        raw = path.read_bytes()
        if sha256_bytes(raw) != listed[name]:
            raise SidecarError("release_checksum_mismatch", f"{name}: SHA256 differs from SHA256SUMS")
        text = raw.decode("utf-8")
        if name == "manifest.json":
            data["manifest"] = json.loads(text)
        else:
            data[name[:-len(".jsonl")]] = [json.loads(line) for line in text.splitlines() if line.strip()]
    data["binding"] = release_binding(release_dir, data["manifest"])
    return data


# ---------------------------------------------------------------------------------------------------- config


def load_config(config: Path | str | None = None) -> dict:
    """Load ``sidecars.json`` and every emitter registration; any problem -> ``SidecarError('config_invalid')``."""
    config_path = Path(config) if config is not None else DEFAULT_SIDECAR_CONFIG
    config_path = resolve(config_path)
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SidecarError("config_invalid", f"cannot read sidecar config {config_path.name}: {error}") from None
    if not isinstance(raw, dict) or set(raw) != CONFIG_KEYS or raw["schema_version"] != CONFIG_SCHEMA_VERSION:
        raise SidecarError("config_invalid", f"sidecar config needs exactly {sorted(CONFIG_KEYS)} with schema_version "
                                             f"{CONFIG_SCHEMA_VERSION!r}")
    required = raw["required_emitters"]
    if not isinstance(required, list) or not all(isinstance(n, str) for n in required):
        raise SidecarError("config_invalid", "required_emitters must be a list of names")
    emitters_dir = resolve(raw["emitters_dir"])
    manifest_schema = resolve(raw["manifest_schema"])
    if not emitters_dir.is_dir():
        raise SidecarError("config_invalid", f"emitters_dir does not exist: {raw['emitters_dir']}")
    if not manifest_schema.is_file():
        raise SidecarError("config_invalid", f"manifest_schema does not exist: {raw['manifest_schema']}")
    try:
        emitter_validator = _validator(EMITTER_SCHEMA)
    except Exception as error:  # noqa: BLE001 - a broken schema file is a config error
        raise SidecarError("config_invalid", f"emitter schema invalid: {error}") from None
    emitters, names, files = [], set(), set()
    for spec_path in sorted(emitters_dir.glob("*.json")):
        try:
            spec = json.loads(spec_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise SidecarError("emitter_invalid", f"{spec_path.name}: {error}") from None
        problem = _first_error(emitter_validator, spec)
        if problem:
            raise SidecarError("emitter_invalid", f"{spec_path.name}: {problem}")
        if not spec["callable"].startswith("graph_builder.corpus."):
            raise SidecarError("emitter_invalid", f"{spec_path.name}: callable must live in graph_builder.corpus")
        if spec["name"] in names or spec["file"] in files or spec["file"] == MANIFEST_NAME:
            raise SidecarError("emitter_invalid", f"{spec_path.name}: duplicate emitter name or file")
        if (spec["format"] == "jsonl") != spec["file"].endswith(".jsonl"):
            raise SidecarError("emitter_invalid", f"{spec_path.name}: format and file extension disagree")
        names.add(spec["name"])
        files.add(spec["file"])
        schema_path = resolve(spec["schema"])
        config_file = resolve(spec["config"]) if spec["config"] else None
        if not schema_path.is_file():
            raise SidecarError("emitter_invalid", f"{spec_path.name}: schema does not exist: {spec['schema']}")
        if config_file is not None and not config_file.is_file():
            raise SidecarError("emitter_invalid", f"{spec_path.name}: config does not exist: {spec['config']}")
        module_name, _, function_name = spec["callable"].partition(":")
        try:
            function = getattr(importlib.import_module(module_name), function_name)
        except (ImportError, AttributeError) as error:
            raise SidecarError("emitter_invalid", f"{spec_path.name}: cannot import {spec['callable']}: {error}") from None
        if not callable(function):
            raise SidecarError("emitter_invalid", f"{spec_path.name}: {spec['callable']} is not callable")
        try:
            row_validator = _validator(schema_path)
        except Exception as error:  # noqa: BLE001
            raise SidecarError("emitter_invalid", f"{spec_path.name}: schema invalid: {error}") from None
        emitters.append({"spec": spec, "spec_path": spec_path, "schema_path": schema_path, "config_path": config_file,
                         "function": function, "validator": row_validator})
    missing = sorted(set(required) - names)
    if missing:
        raise SidecarError("emitter_missing", f"required emitters not registered: {missing}")
    for emitter in emitters:  # a required emitter must run on every path, or a manifest would silently lack it
        spec = emitter["spec"]
        if spec["name"] in required and not set(PATHS) <= set(spec["paths"]):
            raise SidecarError("emitter_invalid", f"{emitter['spec_path'].name}: required emitter must list paths "
                                                  f"{list(PATHS)}")
    emitters.sort(key=lambda e: (e["spec"]["order"], e["spec"]["name"]))
    return {"path": config_path, "raw": raw, "emitters": emitters, "manifest_schema": manifest_schema,
            "required": list(required)}


# ---------------------------------------------------------------------------------------------------- write


def _corpus_blob(corpus: Any, sha256: str) -> Path:
    if hasattr(corpus, "blob"):
        return Path(corpus.blob(sha256))
    from .store import blob_path
    return blob_path(Path(corpus) / "store", sha256)


class _SourcePdfs:
    """``source_pdf(file_id) -> (path | None, reason)``: the one place that decides ``inputs.pdf_signals``."""

    def __init__(self, corpus: Any, files: list[dict]):
        self.corpus = corpus
        self.files = {row["file_id"]: row for row in files}
        self.results: dict[str, tuple[Path | None, str]] = {}

    def __call__(self, file_id: str) -> tuple[Path | None, str]:
        if file_id not in self.results:
            self.results[file_id] = self._resolve(file_id)
        return self.results[file_id]

    def _resolve(self, file_id: str) -> tuple[Path | None, str]:
        if self.corpus is None:
            return None, "not_evaluated: no corpus"
        row = self.files.get(file_id)
        if row is None or not row.get("sha256"):
            return None, f"not_evaluated: unknown file {file_id}"
        blob = _corpus_blob(self.corpus, row["sha256"])
        if not blob.is_file():
            return None, f"not_evaluated: source missing {file_id}"
        from .store import file_sha256
        if file_sha256(blob) != row["sha256"]:
            return None, f"not_evaluated: source sha256 mismatch {file_id}"
        return blob, "evaluated"

    def summary(self) -> str:
        if self.corpus is None:
            return "not_evaluated: no corpus"
        if not self.results:  # a corpus was given, but no emitter of this run asked for a source PDF
            return "not_evaluated: no emitter read a PDF"
        failed = sorted(f"{reason.split(': ', 1)[1]}" for path, reason in self.results.values() if path is None)
        return "evaluated" if not failed else "not_evaluated: " + ", ".join(failed)


def _cross_check(name: str, rows: list, release: dict) -> None:
    ids = {key: {row[key] for row in release[group]} for key, group in ID_KEYS.items()}
    pages = {(row["file_id"], row["page"]) for row in release["pages"]}
    identity = release["manifest"].get("identity")
    for number, row in enumerate(rows):
        for key, known in ids.items():
            value = row.get(key)
            if value is not None and value not in known:
                raise SidecarError("cross_check_failed", f"{name} row {number}: {key} {value!r} not in the release")
        if row.get("page") is not None and (row.get("file_id"), row["page"]) not in pages:
            raise SidecarError("cross_check_failed", f"{name} row {number}: page {row['page']} not in the release")
        if "release_identity" in row and row["release_identity"] != identity:
            raise SidecarError("cross_check_failed", f"{name} row {number}: release_identity differs from the release")


def refuse_inside_release(out: Path, release: Path) -> None:
    if out.resolve().is_relative_to(release.resolve()) or (out / "SHA256SUMS").exists():
        raise SidecarError("out_inside_release", "sidecar output must be outside K1 releases")


def default_out(release: Path) -> Path:
    return DEFAULT_OUT_ROOT / Path(release).resolve().name


def write_sidecars(release: Path | str, out: Path | str | None = None, config: Path | str | None = None,
                   corpus: Any = None, export_findings: dict | None = None, path: str | None = None) -> dict:
    """Run every registered emitter for ``path`` and publish the files with the write protocol of design 1.2.

    Returns ``{"status": "pass", "out", "path", "rows", "inputs"}``. On failure logs one line
    ``ERROR sidecars failed: <code>`` and raises :class:`SidecarError`; the release is never touched.
    """
    try:
        return _write(Path(release), out, config, corpus, export_findings, path)
    except SidecarError as error:
        log.error("sidecars failed: %s", error.code)
        raise
    except Exception as error:  # noqa: BLE001 - any emitter or I/O failure stops the write
        log.error("sidecars failed: %s", "write_failed")
        raise SidecarError("write_failed", f"{type(error).__name__}: {error}") from error


def _write(release: Path, out: Path | str | None, config: Path | str | None, corpus: Any,
           export_findings: dict | None, path: str | None) -> dict:
    from filelock import FileLock

    path = path or ("k1" if export_findings is not None else "standalone")
    if path not in PATHS:
        raise SidecarError("config_invalid", f"path must be one of {PATHS}")
    release = release.resolve()
    out_dir = Path(out) if out is not None else default_out(release)
    refuse_inside_release(out_dir, release)
    if not (release / "manifest.json").is_file() or not (release / "SHA256SUMS").is_file():
        raise SidecarError("release_invalid", f"not a K1 release directory (manifest.json or SHA256SUMS missing): {release.name}")
    settings = load_config(config)
    out_dir.mkdir(parents=True, exist_ok=True)
    with FileLock(str(out_dir / ".qa.lock")):
        temp = out_dir / f".sidecars-tmp-{os.getpid()}"
        try:
            return _publish(release, out_dir, temp, settings, corpus, export_findings, path)
        except BaseException:
            # Any failure once the folder is locked leaves no manifest, so no consumer can use a partial set.
            (out_dir / MANIFEST_NAME).unlink(missing_ok=True)
            raise
        finally:
            shutil.rmtree(temp, ignore_errors=True)


def _publish(release: Path, out_dir: Path, temp: Path, settings: dict, corpus: Any, export_findings: dict | None,
             path: str) -> dict:
    data = load_release(release)
    sources = _SourcePdfs(corpus, data["files"])
    produced = []
    for emitter in settings["emitters"]:
        spec = emitter["spec"]
        if path not in spec["paths"]:
            continue
        config_value = None
        if emitter["config_path"] is not None:
            try:
                config_value = json.loads(emitter["config_path"].read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as error:
                raise SidecarError("emitter_invalid", f"{spec['name']}: config unreadable: {error}") from None
        ctx = EmitterContext(release=data, binding=dict(data["binding"]), corpus=corpus,
                             export_findings=export_findings, spec=spec, config=config_value,
                             config_path=emitter["config_path"], path=path, source_pdf=sources)
        try:
            output = emitter["function"](ctx)
        except SidecarError:
            raise
        except Exception as error:  # noqa: BLE001
            raise SidecarError("emitter_failed", f"{spec['name']}: {type(error).__name__}: {error}") from error
        if not isinstance(output, EmitterOutput):
            raise SidecarError("emitter_failed", f"{spec['name']}: emitter did not return EmitterOutput")
        validator = emitter["validator"]
        if spec["format"] == "jsonl":
            if not isinstance(output.rows, list):
                raise SidecarError("emitter_failed", f"{spec['name']}: jsonl emitter must return rows")
            for number, row in enumerate(output.rows):
                problem = _first_error(validator, row)
                if problem:
                    raise SidecarError("schema_invalid", f"{spec['name']} row {number}: {problem}")
                if row.get("schema_version") != spec["row_schema_version"]:
                    raise SidecarError("schema_invalid", f"{spec['name']} row {number}: schema_version is not "
                                                         f"{spec['row_schema_version']!r}")
            _cross_check(spec["name"], output.rows, data)
            payload = "".join(dumps_row(row) for row in output.rows).encode("utf-8")
            rows = len(output.rows)
        else:
            problem = _first_error(validator, output.obj)
            if problem:
                raise SidecarError("schema_invalid", f"{spec['name']}: {problem}")
            if not isinstance(output.obj, dict) or output.obj.get("schema_version") != spec["row_schema_version"]:
                raise SidecarError("schema_invalid", f"{spec['name']}: schema_version is not {spec['row_schema_version']!r}")
            payload = dumps_document(output.obj).encode("utf-8")
            rows = None
        produced.append((spec, payload, rows, output))

    anchor = settings["path"].parent
    configs = {config_key(settings["path"], anchor): lf_sha256(settings["path"])}
    for emitter in settings["emitters"]:
        configs[config_key(emitter["spec_path"], anchor)] = lf_sha256(emitter["spec_path"])
        configs[config_key(emitter["schema_path"], anchor)] = lf_sha256(emitter["schema_path"])
        if emitter["config_path"] is not None:
            configs[config_key(emitter["config_path"], anchor)] = lf_sha256(emitter["config_path"])
    configs[config_key(settings["manifest_schema"], anchor)] = lf_sha256(settings["manifest_schema"])
    manifest = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "release": data["binding"],
        "generator": dict(GENERATOR),
        "path": path,
        "configs": dict(sorted(configs.items())),
        "inputs": {"export_findings": "evaluated" if export_findings is not None else "not_evaluated: standalone run",
                   "pdf_signals": sources.summary()},
        "files": {spec["file"]: {"emitter": spec["name"], "format": spec["format"],
                                 "schema_version": spec["row_schema_version"], "rows": rows,
                                 "sha256": sha256_bytes(payload), "inputs": dict(output.inputs)}
                  for spec, payload, rows, output in produced},
        "counts": {spec["name"]: output.counts for spec, _, _, output in produced},
    }
    problem = _first_error(_validator(settings["manifest_schema"]), manifest)
    if problem:
        raise SidecarError("schema_invalid", f"{MANIFEST_NAME}: {problem}")

    shutil.rmtree(temp, ignore_errors=True)
    temp.mkdir()
    for spec, payload, _, _ in produced:
        (temp / spec["file"]).write_bytes(payload)
    (temp / MANIFEST_NAME).write_bytes(dumps_document(manifest).encode("utf-8"))
    for spec, payload, _, _ in produced:  # re-read what landed on disk before publishing it
        if sha256_file(temp / spec["file"]) != sha256_bytes(payload):
            raise SidecarError("write_failed", f"{spec['file']}: bytes on disk differ from the emitted bytes")
    (out_dir / MANIFEST_NAME).unlink(missing_ok=True)  # withdraw the old set first
    for spec, _, _, _ in produced:
        os.replace(temp / spec["file"], out_dir / spec["file"])
    os.replace(temp / MANIFEST_NAME, out_dir / MANIFEST_NAME)  # manifest last
    log.debug("sidecars written to %s", out_dir)
    return {"status": "pass", "out": str(out_dir), "path": path,
            "rows": {spec["file"]: rows for spec, _, rows, _ in produced}, "inputs": manifest["inputs"]}


# ---------------------------------------------------------------------------------------------------- consumers


def _read_verified(release_dir: Path, sidecar_dir: Path, schema: Path | None) -> tuple[bool, str, dict | None, dict]:
    release_dir, sidecar_dir = Path(release_dir), Path(sidecar_dir)
    manifest_path = sidecar_dir / MANIFEST_NAME
    if not manifest_path.is_file():
        return False, "no sidecar manifest", None, {}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return False, f"sidecar manifest unreadable: {error}", None, {}
    try:
        problem = _first_error(_validator(schema or DEFAULT_MANIFEST_SCHEMA), manifest)
    except Exception as error:  # noqa: BLE001
        return False, f"manifest schema unavailable: {error}", None, {}
    if problem:
        return False, f"sidecar manifest invalid: {problem}", None, {}
    sums, release_manifest = release_dir / "SHA256SUMS", release_dir / "manifest.json"
    if not sums.is_file() or not release_manifest.is_file():
        return False, "release has no SHA256SUMS or manifest.json", None, {}
    try:
        identity = json.loads(release_manifest.read_text(encoding="utf-8")).get("identity")
    except (OSError, json.JSONDecodeError) as error:
        return False, f"release manifest unreadable: {error}", None, {}
    if manifest["release"]["sha256sums_sha256"] != sha256_file(sums):
        return False, "sidecars belong to another release (SHA256SUMS differs)", None, {}
    if manifest["release"]["manifest_identity"] != identity:
        return False, "sidecars belong to another release (manifest identity differs)", None, {}
    payloads = {}
    for name, entry in sorted(manifest["files"].items()):
        path = sidecar_dir / name
        if Path(name).name != name or not path.is_file():
            return False, f"{name}: missing", None, {}
        raw = path.read_bytes()
        if sha256_bytes(raw) != entry["sha256"]:
            return False, f"{name}: sha256 differs from the manifest", None, {}
        if entry["format"] == "jsonl":
            count = sum(1 for line in raw.decode("utf-8").splitlines() if line.strip())
            if count != entry["rows"]:
                return False, f"{name}: row count differs from the manifest", None, {}
        payloads[name] = raw
    return True, "ok", manifest, payloads


def verify_sidecars(release_dir: Path | str, sidecar_dir: Path | str,
                    manifest_schema: Path | None = None) -> tuple[bool, str, dict | None]:
    """Consumer rule: manifest valid, bound to this release, every listed file matches its sha256 and rows."""
    ok, reason, manifest, _ = _read_verified(Path(release_dir), Path(sidecar_dir), manifest_schema)
    return ok, reason, manifest


def load_verified_sidecars(release_dir: Path | str, sidecar_dir: Path | str,
                           manifest_schema: Path | None = None) -> dict | None:
    """Parsed sidecars that pass :func:`verify_sidecars` (parsed from the same bytes that were hashed), else None."""
    ok, _, manifest, payloads = _read_verified(Path(release_dir), Path(sidecar_dir), manifest_schema)
    if not ok:
        return None
    files = {}
    for name, raw in payloads.items():
        text = raw.decode("utf-8")
        if manifest["files"][name]["format"] == "jsonl":
            files[name] = [json.loads(line) for line in text.splitlines() if line.strip()]
        else:
            files[name] = json.loads(text)
    return {"manifest": manifest, "files": files}
