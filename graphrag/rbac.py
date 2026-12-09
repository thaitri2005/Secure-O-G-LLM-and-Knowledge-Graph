"""Consumer-side RBAC policy and fail-closed sidecar verification (RFC-K1-v1.1, D-71).

Enforces record-level access control BEFORE BM25/vector ranking, graph traversal, and LLM context assembly.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .events import Event


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


@dataclass(frozen=True)
class AccessPolicy:
    """Fail-closed record-level access policy."""
    chunk_roles: dict[str, frozenset[str]] = field(default_factory=dict)
    file_roles: dict[str, frozenset[str]] = field(default_factory=dict)
    page_roles: dict[tuple[str, int], frozenset[str]] = field(default_factory=dict)
    known_roles: frozenset[str] = field(default_factory=frozenset)
    verified: bool = False

    @classmethod
    def deny_all(cls) -> "AccessPolicy":
        return cls(verified=False)

    @classmethod
    def from_rows(cls, rows: list[dict[str, Any]], verified: bool = True) -> "AccessPolicy":
        chunk_roles: dict[str, frozenset[str]] = {}
        file_roles: dict[str, frozenset[str]] = {}
        page_roles: dict[tuple[str, int], frozenset[str]] = {}
        all_roles: set[str] = set()
        for row in rows:
            roles = frozenset(str(r) for r in (row.get("allowed_roles") or []))
            all_roles |= roles
            rtype = row.get("record_type")
            if rtype == "chunk" and row.get("chunk_id"):
                chunk_roles[str(row["chunk_id"])] = roles
            elif rtype == "file" and row.get("file_id"):
                wroles = frozenset(str(r) for r in (row.get("whole_document_roles") or roles))
                file_roles[str(row["file_id"])] = wroles
                all_roles |= wroles
            elif rtype == "page" and row.get("file_id") and row.get("page") is not None:
                page_roles[(str(row["file_id"]), int(row["page"]))] = roles
        return cls(
            chunk_roles=chunk_roles,
            file_roles=file_roles,
            page_roles=page_roles,
            known_roles=frozenset(all_roles),
            verified=verified,
        )

    @classmethod
    def from_sidecars(cls, release_dir: Path, sidecar_dir: Path) -> "AccessPolicy":
        """Load and verify `security_metadata.jsonl` against `sidecars-manifest.json` and `release_dir`.

        Fail-closed: any missing file, digest mismatch, or row count mismatch returns `deny_all()`.
        """
        manifest_path = sidecar_dir / "sidecars-manifest.json"
        sec_path = sidecar_dir / "security_metadata.jsonl"
        sums_path = release_dir / "SHA256SUMS"
        rel_manifest_path = release_dir / "manifest.json"
        if not (manifest_path.is_file() and sec_path.is_file() and sums_path.is_file() and rel_manifest_path.is_file()):
            return cls.deny_all()
        try:
            s_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            r_manifest = json.loads(rel_manifest_path.read_text(encoding="utf-8"))
            rel_block = s_manifest.get("release") or {}
            if rel_block.get("sha256sums_sha256") != _sha256_file(sums_path):
                return cls.deny_all()
            if rel_block.get("manifest_identity") != r_manifest.get("identity"):
                return cls.deny_all()
            sec_meta = (s_manifest.get("files") or {}).get("security_metadata.jsonl") or {}
            if sec_meta.get("sha256") != _sha256_file(sec_path):
                return cls.deny_all()
            rows = [json.loads(line) for line in sec_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            if sec_meta.get("rows") is not None and len(rows) != int(sec_meta["rows"]):
                return cls.deny_all()
            return cls.from_rows(rows, verified=True)
        except (OSError, ValueError, KeyError, TypeError):
            return cls.deny_all()

    def can_read_chunk(self, chunk_id: str, role: str | None) -> bool:
        if not self.verified or not role:
            return False
        return role in self.chunk_roles.get(chunk_id, frozenset())

    def can_read_page(self, file_id: str, page: int, role: str | None) -> bool:
        if not self.verified or not role:
            return False
        return role in self.page_roles.get((file_id, int(page)), frozenset())

    def allowed_chunks(self, role: str | None) -> set[str]:
        if not self.verified or not role:
            return set()
        return {cid for cid, roles in self.chunk_roles.items() if role in roles}

    def filter_facts(self, facts: list[dict[str, Any]], role: str | None) -> list[dict[str, Any]]:
        """Keep a fact only if ALL its source chunk IDs are readable by `role`."""
        if not self.verified or not role:
            return []
        out: list[dict[str, Any]] = []
        for f in facts:
            chunks = f.get("chunks") or ([f["chunk"]] if f.get("chunk") else [])
            if chunks and all(self.can_read_chunk(str(c), role) for c in chunks):
                out.append(f)
        return out

    def filter_events(self, events: list[Event], role: str | None) -> list[Event]:
        """Keep an event only if ALL its source chunk IDs are readable by `role`."""
        if not self.verified or not role:
            return []
        return [e for e in events if e.chunks and all(self.can_read_chunk(str(c), role) for c in e.chunks)]


def run_zero_leakage_check() -> dict[str, Any]:
    """Execute an in-process adversarial RBAC check and return the actual count of leaked records.

    Called by `graphrag.bench gate` so `b10-rbac-zero-leakage` measures real enforcement rather than file presence.
    """
    from .data import Chunk
    from .lanes import Engine

    rows = [
        {"record_type": "chunk", "chunk_id": "f_ops:s1:c0", "allowed_roles": ["drilling_engineer", "operations_manager", "executive"]},
        {"record_type": "chunk", "chunk_id": "f_fin:s1:c0", "allowed_roles": ["finance_controller", "operations_manager", "executive"]},
        {"record_type": "page", "file_id": "f_ops", "page": 1, "allowed_roles": ["drilling_engineer", "operations_manager", "executive"]},
        {"record_type": "page", "file_id": "f_fin", "page": 1, "allowed_roles": ["finance_controller", "operations_manager", "executive"]},
    ]
    policy = AccessPolicy.from_rows(rows, verified=True)
    ops_c = Chunk("f_ops:s1:c0", "f_ops", 1, "text", "AK-3 reached 1955 ft.", "Summary")
    fin_c = Chunk("f_fin:s1:c0", "f_fin", 1, "text", "AK-3 AFE Amount: $4,250,000.", "Cost")
    facts = [
        {"well": "AK-3", "property": "total_depth", "value": "1955", "unit": "ft", "qualifier": "actual", "context": {}, "chunk": "f_ops:s1:c0", "chunks": ["f_ops:s1:c0"]},
        {"well": "AK-3", "property": "afe_cost", "value": "4250000", "unit": "USD", "qualifier": "actual", "context": {}, "chunk": "f_fin:s1:c0", "chunks": ["f_fin:s1:c0"]},
    ]
    events = [
        Event("2016-08-20", "00:00", "06:00", 6.0, 1955.0, "DRILL", None, "Drilling", ("f_ops:s1:c0",)),
        Event("2016-08-20", "06:00", "12:00", 6.0, 1955.0, "COST", None, "AFE $4.25M", ("f_fin:s1:c0",)),
    ]
    engine = Engine([ops_c, fin_c], [], events, facts, access=policy)
    leaked = 0

    eng = engine.for_role("drilling_engineer")
    leaked += sum(1 for c in eng.eow_chunks if c.id == "f_fin:s1:c0")
    leaked += sum(1 for f in eng.facts if f["chunk"] == "f_fin:s1:c0")
    leaked += sum(1 for ev in eng.events if "f_fin:s1:c0" in ev.chunks)
    if policy.can_read_page("f_fin", 1, "drilling_engineer"):
        leaked += 1

    anon = engine.for_role("unknown_role")
    leaked += len(anon.eow_chunks) + len(anon.facts) + len(anon.events)

    denied = AccessPolicy.deny_all()
    if denied.can_read_chunk("f_ops:s1:c0", "executive"):
        leaked += 1

    return {"probes": 6, "leaked_records": leaked}
