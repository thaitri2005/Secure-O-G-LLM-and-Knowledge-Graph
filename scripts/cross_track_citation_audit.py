"""Audit the evidence visible in recorded Track B results without calling a model."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
from functools import cache
import hashlib
import json
import math
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
RUNS = ("E32_stores_prototype", "E32_cpu_k1_prototype", "E33_cpu_coordinator_pool", "E34_reasoning_probe_v1_cpu",
        "E17_answers_bm25_k5_qwen3-8b", "E17_answers_bm25_k5_qwen3-4b_withhold",
        "E17_answers_bm25_k5_qwen2.5-7b", "E17_answers_bm25_k5_llama-3.1-8b")
CARDS = {
    RUNS[4]: ("Qwen3-8B", 8, "Apache-2.0", "https://huggingface.co/Qwen/Qwen3-8B"),
    RUNS[5]: ("Qwen3-4B-Instruct-2507", 4, "Apache-2.0", "https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507"),
    RUNS[6]: ("Qwen2.5-7B-Instruct", 7, "Apache-2.0", "https://huggingface.co/Qwen/Qwen2.5-7B-Instruct"),
    RUNS[7]: ("Llama-3.1-8B-Instruct", 8, "Llama 3.1 Community License", "https://huggingface.co/meta-llama/Llama-3.1-8B-Instruct"),
}
NUMBER = re.compile(r"(?<![\w.])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\d.])")


def numeric_tokens(value: str) -> list[Decimal]:
    clean = re.sub(r"\[(?:[A-Z]\d+(?:,\s*)?)+\]", "", value)
    return [Decimal(match.replace(",", "")) for match in NUMBER.findall(clean)]


def metric(hits: int, total: int) -> dict:
    return {"numerator": hits, "denominator": total, "percent": round(100 * hits / total, 2) if total else None}


def rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_bytes().splitlines() if line.strip()]


def in_bounds(chunk: dict, pages: dict) -> bool:
    regions = chunk["regions"]
    if not regions:
        return False
    for region in regions:
        page = pages.get((chunk["file_id"], region["page"]))
        x0, y0, x1, y1 = region["bbox"]
        if (page is None or region["page"] not in chunk["pages"] or not all(math.isfinite(x) for x in region["bbox"])
                or not -0.01 <= x0 < x1 <= page["width"] + 0.01
                or not -0.01 <= y0 < y1 <= page["height"] + 0.01):
            return False
    return True


class Provenance:
    def __init__(self, release: Path, legacy_chunks: Path):
        self.v1 = {row["chunk_id"]: row for row in rows(release / "chunks.jsonl")}
        self.v0 = {row["chunk_id"]: row for row in rows(legacy_chunks)}
        self.pages = {(row["file_id"], row["page"]): row for row in rows(release / "pages.jsonl")}
        self.files = {row["file_id"]: row for row in rows(release / "files.jsonl")}
        self.documents = {row["doc_id"]: row["file_id"] for row in self.files.values()}
        self.mapping = {row["old_chunk_id"]: row for row in json.loads((release / "legacy_chunk_ids.json").read_bytes())}

    @cache
    def source_pages(self, file_id: str) -> int:
        import pypdfium2

        file = self.files[file_id]
        path = ROOT / "data/raw" / file["original_name"]
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != file["sha256"]:
            return 0
        with pypdfium2.PdfDocument(path) as pdf:
            return len(pdf) if len(pdf) == file["page_count"] else 0

    def resolve(self, ident: str) -> tuple[str, bool, str] | None:
        old = self.v0.get(ident)
        mapped = self.mapping.get(ident)
        chunk = self.v1.get(ident if mapped is None else mapped["new_chunk_id"])
        if chunk and (mapped is None or (old is not None and mapped["old_page"] == old["page"]
                                         and mapped["new_page"] in chunk["pages"])):
            file_id = chunk["file_id"]
            if all((file_id, page) in self.pages and 1 <= page <= self.source_pages(file_id) for page in chunk["pages"]):
                return "mapped_v1" if mapped else "direct_v1", in_bounds(chunk, self.pages), (old or chunk)["text"]
        if old and (file_id := self.documents.get(old["doc_id"])) and (file_id, old["page"]) in self.pages:
            if 1 <= old["page"] <= self.source_pages(file_id):
                return "legacy_page_only", False, old["text"]
        return None


def audit_rows(rows: list[dict], provenance: Provenance) -> dict:
    counts = Counter()
    resolution = Counter()
    outcomes = []
    for row in rows:
        cited = list(dict.fromkeys(citation["chunk"] for citation in row.get("citations", []) if citation.get("chunk")))
        evidence = {}
        for ident in cited:
            result = provenance.resolve(ident)
            if result is None:
                resolution["unresolved"] += 1
                continue
            kind, spatial, text = result
            resolution[kind] += 1
            counts["spatial"] += spatial
            evidence[ident] = [text]
        for fact in row.get("shown_facts", []):
            if fact.get("chunk") in evidence and "value" in fact:
                evidence[fact["chunk"]].append(str(fact["value"]))
        for item in (row.get("reasoning") or {}).get("evidence", []):
            if item.get("chunk") in evidence and isinstance(item.get("text"), str):
                evidence[item["chunk"]].append(item["text"])
        counts["questions_with_citations"] += bool(cited)
        counts["citations"] += len(cited)
        counts["resolved"] += len(evidence)
        numbers = []
        if row["status"] == "answered":
            counts["answered"] += 1
            raw_values = row.get("values") or ([row["answer_text"]] if row.get("answer_text") else [])
            numbers = list(dict.fromkeys(number for value in raw_values for number in numeric_tokens(str(value))))
        grounded = 0
        if numbers and cited:
            available = {number for texts in evidence.values() for text in texts for number in numeric_tokens(text)}
            grounded = sum(number in available for number in numbers)
            counts["numeric_assessed"] += len(numbers)
            counts["numeric_grounded"] += grounded
        elif numbers:
            counts["numeric_without_citation_trace"] += len(numbers)
        outcomes.append({"id": row["id"], "cited_chunks": len(cited), "resolved_chunks": len(evidence),
                         "numeric_claims": len(numbers), "numeric_grounded": grounded if cited else None})
    v1 = resolution["mapped_v1"] + resolution["direct_v1"]
    return {"status": "VERIFIED" if counts["citations"] else "NOT EVALUATED",
            "questions": len(rows), "answered": counts["answered"], "questions_with_citations": counts["questions_with_citations"],
            "citation_resolution": metric(counts["resolved"], counts["citations"]), "resolution_paths": dict(resolution),
            "spatial_provenance": metric(counts["spatial"], v1),
            "numeric_groundedness": metric(counts["numeric_grounded"], counts["numeric_assessed"]),
            "numeric_without_citation_trace": counts["numeric_without_citation_trace"], "rows": outcomes}


def run(release: Path) -> dict:
    legacy = ROOT / "data/processed/gdr_chunks_full.jsonl"
    provenance = Provenance(release, legacy)
    reports, models = {}, {}
    for name in RUNS:
        path = ROOT / "graphrag/results" / f"{name}.json"
        raw = path.read_bytes()
        recorded = json.loads(raw)
        reports[name] = {"source": path.relative_to(ROOT).as_posix(), "sha256": hashlib.sha256(raw).hexdigest(),
                         **audit_rows(recorded["rows"], provenance)}
        if name in CARDS:
            label, size, license_class, card = CARDS[name]
            correct, total = map(int, recorded["correct_total"].split("/"))
            models[name] = {"model": label, "nominal_parameters_b": size, "strictly_under_8b": size < 8,
                            "license": license_class, "model_card": card, "accuracy": metric(correct, total)}
    totals = {}
    for key in ("citation_resolution", "spatial_provenance", "numeric_groundedness"):
        totals[key] = metric(sum(r[key]["numerator"] for r in reports.values()),
                             sum(r[key]["denominator"] for r in reports.values()))
    return {"status": "VERIFIED", "llm_calls": 0, "runs": reports, "pooled_recorded_occurrences": totals,
            "models": models, "legacy_bundle_sha256": hashlib.sha256(legacy.read_bytes()).hexdigest()}
