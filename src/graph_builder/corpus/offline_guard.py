"""Offline NDA mode for the corpus command line (WS4, design 5.2): no network, local weights only, ignored paths only.

Active when ``--offline`` is given or ``configs/corpus/offline_nda.json`` sets ``offline_nda_mode: true``. Inactive, it
changes nothing. Two phases:

1. ``apply_early(args)`` runs right after argument parsing, before logging creates ``<corpus>/logs/`` and before any
   Docling import: sets the configured environment variables (HF/Transformers offline, RapidOCR model source check
   off), wraps the in-process socket functions so that any non-loopback connection or name lookup raises
   :class:`OfflineViolation`, refuses the network commands (``models``, ``add --url``) and checks with
   ``git check-ignore`` that every NDA input/output path inside the repository is git-ignored. A fatal result returns
   before anything is written.
2. ``preflight(corpus_config, models, config)`` runs once the corpus is open: lists missing local OCR model files and
   Docling weights (Hugging Face cache, ``local_files_only``). Missing weights are fatal for ``process``.

Limits: the socket block covers this Python process only (not subprocesses or other tools). It guards against mistakes
and is not a security boundary.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import ipaddress
import json
import os
from pathlib import Path
import socket
import subprocess
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG = REPO / "configs/corpus/offline_nda.json"
SCHEMA_VERSION = "offline-nda/1"
CONFIG_KEYS = {"schema_version", "offline_nda_mode", "env", "block_sockets", "allow_loopback", "preflight",
               "unignored_path_action"}
GIT_TIMEOUT_SECONDS = 10
DEFAULT_OUT_ROOT = Path("data/interim/qa")
NETWORK_REFUSED = "offline mode: network download disabled"


class OfflineViolation(OSError):
    """An outbound connection or name lookup attempted while the offline guard is active."""


# ---------------------------------------------------------------------------------------------------- config


def load_offline_config(path: Path | str | None = None) -> dict:
    """Read and validate ``offline_nda.json``; every key is required, unknown keys are rejected."""
    resolved = DEFAULT_CONFIG if path is None else (REPO / Path(path)).resolve()
    try:
        raw = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"offline config {resolved.name} cannot be read: {error}") from None
    if not isinstance(raw, dict) or set(raw) != CONFIG_KEYS or raw["schema_version"] != SCHEMA_VERSION:
        raise ValueError(f"offline config needs exactly {sorted(CONFIG_KEYS)} with schema_version {SCHEMA_VERSION!r}")
    for key in ("offline_nda_mode", "block_sockets", "allow_loopback"):
        if type(raw[key]) is not bool:
            raise ValueError(f"offline config {key} must be a boolean")
    if not isinstance(raw["env"], dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in raw["env"].items()):
        raise ValueError("offline config env must map variable names to strings")
    if raw["unignored_path_action"] not in ("error", "warn"):
        raise ValueError("offline config unignored_path_action must be error or warn")
    pre = raw["preflight"]
    docling = pre.get("docling_models") if isinstance(pre, dict) else None
    if (not isinstance(pre, dict) or set(pre) != {"ocr_models", "docling_models"} or type(pre["ocr_models"]) is not bool
            or not isinstance(docling, dict) or set(docling) != {"hf_repos", "artifacts_path", "docling_version"}
            or not isinstance(docling["hf_repos"], list) or any(not isinstance(r, str) or "/" not in r for r in docling["hf_repos"])
            or not (docling["artifacts_path"] is None or isinstance(docling["artifacts_path"], str))
            or not (docling["docling_version"] is None or isinstance(docling["docling_version"], str))):
        raise ValueError("offline config preflight needs ocr_models (boolean) and docling_models "
                         "{hf_repos: [repo ids], artifacts_path: str|null, docling_version: str|null}")
    return raw


# ---------------------------------------------------------------------------------------------------- report


@dataclass
class OfflineReport:
    active: bool
    source: str | None = None
    env: dict = field(default_factory=dict)
    sockets: str = "not_blocked"
    paths: list = field(default_factory=list)
    preflight: list = field(default_factory=list)
    messages: list = field(default_factory=list)
    fatal: str | None = None
    _previous_env: dict = field(default_factory=dict, repr=False)
    _socket_guard: "SocketGuard | None" = field(default=None, repr=False)

    def as_dict(self) -> dict:
        return {"active": self.active, "source": self.source, "env": dict(self.env), "sockets": self.sockets,
                "paths": list(self.paths), "preflight": list(self.preflight), "fatal": self.fatal}

    def restore(self) -> None:
        """Undo the environment and socket changes (tests and in-process callers)."""
        if self._socket_guard is not None:
            self._socket_guard.restore()
            self._socket_guard = None
        for key, value in self._previous_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._previous_env = {}


# ---------------------------------------------------------------------------------------------------- sockets


def _host_of(address: Any) -> str | None:
    """Host of an AF_INET/AF_INET6 address tuple; None for local (AF_UNIX path) addresses."""
    if isinstance(address, tuple) and address:
        host = address[0]
        return host.decode() if isinstance(host, bytes) else str(host)
    return None


def is_loopback(host: str | None) -> bool:
    if host is None:
        return True
    name = host.strip("[]").split("%", 1)[0]
    if name.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


class SocketGuard:
    """Wraps ``socket.socket.connect``/``connect_ex``, ``socket.create_connection`` and ``socket.getaddrinfo``."""

    def __init__(self, allow_loopback: bool = True):
        self.allow_loopback = allow_loopback
        self.saved = {"connect": socket.socket.connect, "connect_ex": socket.socket.connect_ex,
                      "create_connection": socket.create_connection, "getaddrinfo": socket.getaddrinfo}
        self.own_methods = {name: socket.socket.__dict__[name] for name in ("connect", "connect_ex")
                            if name in socket.socket.__dict__}
        guard = self

        def check(host: str | None, what: str) -> None:
            if host is None and what != "getaddrinfo":
                return
            if guard.allow_loopback and is_loopback(host):
                return
            raise OfflineViolation(f"offline mode: outbound {what} to {host!r} blocked")

        def connect(sock, address):
            check(_host_of(address), "connect")
            return guard.saved["connect"](sock, address)

        def connect_ex(sock, address):
            check(_host_of(address), "connect")
            return guard.saved["connect_ex"](sock, address)

        def create_connection(address, *args, **kwargs):
            check(_host_of(address), "connect")
            return guard.saved["create_connection"](address, *args, **kwargs)

        def getaddrinfo(host, *args, **kwargs):
            if host is not None:
                check(host.decode() if isinstance(host, bytes) else str(host), "getaddrinfo")
            return guard.saved["getaddrinfo"](host, *args, **kwargs)

        socket.socket.connect = connect
        socket.socket.connect_ex = connect_ex
        socket.create_connection = create_connection
        socket.getaddrinfo = getaddrinfo

    def restore(self) -> None:
        for name in ("connect", "connect_ex"):  # inherited from _socket.socket unless the subclass defined its own
            if name in self.own_methods:
                setattr(socket.socket, name, self.own_methods[name])
            elif name in socket.socket.__dict__:
                delattr(socket.socket, name)
        socket.create_connection = self.saved["create_connection"]
        socket.getaddrinfo = self.saved["getaddrinfo"]


# ---------------------------------------------------------------------------------------------------- git-ignore


def ignore_status(path: Path, *, repo: Path = REPO, runner: Callable[..., Any] = subprocess.run) -> str:
    """``ignored`` / ``not_ignored`` / ``outside_repository`` / ``gitignore_unknown`` for one path."""
    resolved = Path(path).resolve()
    try:
        relative = resolved.relative_to(repo.resolve())
    except ValueError:
        return "outside_repository"
    try:
        completed = runner(["git", "check-ignore", "-q", "--", relative.as_posix() or "."], cwd=str(repo),
                           capture_output=True, timeout=GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError):  # git missing, timeout
        return "gitignore_unknown"
    return {0: "ignored", 1: "not_ignored"}.get(completed.returncode, "gitignore_unknown")


def nda_paths(args: Any) -> list[tuple[str, Path]]:
    """Every NDA input/output path argument, plus the default sidecar/QA output root when one is used."""
    found: list[tuple[str, Path]] = []
    for name in ("corpus", "out", "sidecar_out", "release"):
        value = getattr(args, name, None)
        if value is not None:
            found.append((name, Path(value)))
    for value in getattr(args, "paths", None) or []:
        found.append(("paths", Path(value)))
    command = getattr(args, "command", None)
    sidecars_on = getattr(args, "sidecars", True) is not False
    if (command == "k1" and sidecars_on and getattr(args, "sidecar_out", None) is None) or (
            command in ("qa", "sidecars") and getattr(args, "out", None) is None):
        found.append(("default_out", DEFAULT_OUT_ROOT))
    return found


# ---------------------------------------------------------------------------------------------------- phases


def apply_early(args: Any, config: dict | None = None, *, runner: Callable[..., Any] = subprocess.run,
                repo: Path = REPO) -> OfflineReport:
    """Phase 1. Returns an inactive report (nothing changed) unless ``--offline`` or ``offline_nda_mode`` is set."""
    if config is None:
        config = load_offline_config(getattr(args, "offline_config", None))
    flag = bool(getattr(args, "offline", False))
    if not flag and not config["offline_nda_mode"]:
        return OfflineReport(active=False)
    report = OfflineReport(active=True, source="--offline" if flag else "offline_nda_mode")
    for key, value in sorted(config["env"].items()):
        report._previous_env[key] = os.environ.get(key)
        os.environ[key] = value
        report.env[key] = value
    if config["block_sockets"]:
        report._socket_guard = SocketGuard(allow_loopback=config["allow_loopback"])
        report.sockets = "blocked_except_loopback" if config["allow_loopback"] else "blocked"
    command = getattr(args, "command", None)
    if command == "models" or (command == "add" and getattr(args, "url", None)):
        report.fatal = NETWORK_REFUSED
        return report
    action = config["unignored_path_action"]
    for name, path in nda_paths(args):
        status = ignore_status(path, repo=repo, runner=runner)
        entry = {"argument": name, "path": path.as_posix(), "status": status}
        report.paths.append(entry)
        if status in ("not_ignored", "gitignore_unknown"):
            reason = (f"offline mode: {name} path {path.as_posix()} is not git-ignored" if status == "not_ignored"
                      else f"offline mode: cannot confirm that {name} path {path.as_posix()} is git-ignored")
            if action == "error":
                report.fatal = report.fatal or reason
            else:
                report.messages.append(f"WARNING {reason}")
    return report


def preflight(corpus_config: dict, models: Path, config: dict, *, docling_version: str | None = None,
              local_snapshot: Callable[[str], Any] | None = None) -> list[dict]:
    """Phase 2: local OCR model files and Docling weights. Status ``ok`` / ``missing`` / ``UNKNOWN`` (never assumed ok)."""
    entries: list[dict] = []
    checks = config["preflight"]
    if checks["ocr_models"]:
        from .ocr_engines import model_files, ocr_config

        for path in model_files(Path(models), ocr_config(corpus_config.get("ocr"))):
            entries.append({"check": "ocr_model", "path": Path(path).as_posix(),
                            "status": "ok" if Path(path).is_file() else "missing"})
    docling = checks["docling_models"]
    if not docling["hf_repos"] and docling["artifacts_path"] is None:
        entries.append({"check": "docling_weights", "status": "UNKNOWN", "detail": "no hf_repos or artifacts_path configured"})
    if local_snapshot is None:
        def local_snapshot(repo_id: str, revision: str | None = None) -> Any:
            from huggingface_hub import snapshot_download
            return snapshot_download(repo_id, revision=revision, local_files_only=True)
    for repo_id in docling["hf_repos"]:  # "owner/name" or "owner/name@revision" (the revision Docling downloads)
        name, _, revision = repo_id.partition("@")
        try:
            local_snapshot(name, revision or None)
            status, detail = "ok", None
        except ImportError as error:
            status, detail = "UNKNOWN", f"{type(error).__name__}: {error}"
        except Exception as error:  # noqa: BLE001 - LocalEntryNotFoundError and friends: not in the local cache
            status, detail = "missing", type(error).__name__
        entry = {"check": "docling_weights", "repo": repo_id, "status": status}
        if detail:
            entry["detail"] = detail
        entries.append(entry)
    if docling["artifacts_path"] is not None:
        folder = (REPO / Path(docling["artifacts_path"])).resolve()
        entries.append({"check": "docling_artifacts", "path": docling["artifacts_path"],
                        "status": "ok" if folder.is_dir() else "missing"})
    expected = docling["docling_version"]
    if docling_version is None:
        try:
            from importlib.metadata import version
            docling_version = version("docling")
        except Exception:  # noqa: BLE001
            docling_version = None
    entries.append({"check": "docling_version", "expected": expected, "installed": docling_version,
                    "status": "UNKNOWN" if expected is None or docling_version is None
                    else "ok" if expected == docling_version else "mismatch"})
    return entries


def missing_weights(entries: list[dict]) -> list[str]:
    return [entry.get("path") or entry.get("repo") or entry["check"] for entry in entries if entry["status"] == "missing"]
