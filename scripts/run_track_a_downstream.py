"""Measure Track B events, retrieval and text size on frozen Track A releases."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
import gzip
from pathlib import Path
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from docling_core.transforms.serializer.markdown import MarkdownDocSerializer
from docling_core.types.doc import DoclingDocument

from graph_builder.corpus.chunking import table_parts
from graph_builder.corpus.legacy_ids import summarize_legacy_map
from graph_builder.corpus.process import output_directory
from graph_builder.corpus.store import file_sha256
from graph_builder.ingestion.filters import clean_text
from graphrag.data import AK3, FACTS, load_chunks, load_questions
from graphrag.events import Event, TIME, TIME_KEY, build_events, plan_value
from graphrag.retrieval import BM25, DateRouter, WellRouter, page_dates, question_dates, tokens
from graphrag.scoring import normalize, score_answer
from scripts import compare_k1_releases as compare
from scripts.build_track_a_eval_release import CatalogState
from scripts.check_k1_graphrag_compat import search_ranks
from scripts.run_track_a_ablation import SPEC, read_json, write_json
from scripts.run_track_a_component_ablation import OUT, compatibility

FULL = OUT / "components/full/release"
STAGES = {"c0_raw_docling": ROOT / "data/interim/ablation/C0_raw_docling",
          "c4_demo_v2": ROOT / "data/interim/ablation/C4_full_track_a", "demo_v3": FULL}
DAILY_SETS = ("ak3_daily_v0", "ak3_daily_heldout_v0")
EVENT_RUNS = {"ak3_events_v0": "E28_graph_fixed_seen.json", "ak3_events_heldout_v0": "E28_heldout_graph.json"}


def retriever_metrics(release: Path) -> dict:
    questions, facts = load_questions()
    supported = [q for q in questions if q["gold"]]
    legacy = read_json(release / "legacy_chunk_ids.json")
    mapping = {row["old_chunk_id"]: row for row in legacy}
    eowr = load_chunks([AK3], release / "chunks.jsonl")
    index = BM25(eowr)
    evidence, page_evidence = {}, {}
    relevant = set()
    for q in supported:
        old_ids = {cid for fact in q["gold"] for cid in facts[fact]["chunks"]}
        relevant.update(old_ids)
        matched = {mapping[cid]["new_chunk_id"] for cid in old_ids if mapping[cid]["new_chunk_id"]}
        pages = {mapping[cid]["old_page"] for cid in old_ids if not mapping[cid]["new_chunk_id"]}
        evidence[q["id"]] = matched
        page_evidence[q["id"]] = matched | {c.id for c in eowr if c.page in pages}
    chunk_ranks = search_ranks(index, supported, lambda q: evidence[q["id"]])
    page_ranks = search_ranks(index, supported, lambda q: page_evidence[q["id"]])
    return {"prototype_questions": len(questions), "questions_with_gold": len(supported), "eowr_chunks": len(eowr),
            "linked_question_gold_chunks": [sum(bool(mapping[cid]["new_chunk_id"]) for cid in relevant), len(relevant)],
            "hit_at_5": [sum(rank is not None and rank <= 5 for rank in chunk_ranks), len(supported)],
            "hit_at_5_page_fallback": [sum(rank is not None and rank <= 5 for rank in page_ranks), len(supported)],
            "questions_with_mapped_evidence": sum(bool(ids) for ids in evidence.values()),
            "legacy_map": summarize_legacy_map(legacy, read_json(FACTS)),
            "ranks": {q["id"]: {"mapped_ids": sorted(evidence[q["id"]]), "rank": rank, "page_rank": page_rank}
                      for q, rank, page_rank in zip(supported, chunk_ranks, page_ranks)}}


def events_and_coverage(release: Path) -> dict:
    chunks_path = release / "chunks.jsonl"
    chunks = compare.rows(release, "chunks")
    daily_chunks = [row for row in chunks if "dailyreport" in row["doc_id"]]
    ids = {row["doc_id"] for row in daily_chunks} | {row["doc_id"] for row in chunks if "-appx-23-" in row["doc_id"]}
    dates = {}
    for row in daily_chunks:
        date = (row.get("context") or {}).get("report_date")
        if date:
            for page in row.get("pages") or [row["page"]]:
                dates.setdefault((row["doc_id"], page), normalize(date))
    tables = [t for t in compare.rows(release, "tables") if t["doc_id"] in ids]
    events, stats = build_events(load_chunks(sorted(ids), chunks_path), tables, dates)
    events = [asdict(e) for e in events]
    present = Counter(key for event in events for key, value in event.items() if value is not None and value != "" and value != [])
    fields = ("date", "start", "end", "hours", "end_md", "code", "description", "chunks", "npt_code")
    return {"event_fields": {key: [present[key], len(events)] for key in fields}, "events": events,
            "builder_counts": stats, "daily_context": [sum(bool(row.get("context")) for row in daily_chunks), len(daily_chunks)],
            "daily_report_date": [sum(bool((row.get("context") or {}).get("report_date")) for row in daily_chunks), len(daily_chunks)],
            "daily_well": [sum(bool((row.get("context") or {}).get("well")) for row in daily_chunks), len(daily_chunks)]}


def text_size(texts: list[str]) -> dict:
    return {"chunks": len(texts), "characters": sum(map(len, texts)), "bm25_tokens": sum(len(tokens(text)) for text in texts)}


def chunk_size(release: Path) -> dict:
    chunks = compare.rows(release, "chunks")
    return {"all": text_size([row["text"] for row in chunks]),
            "table": text_size([row["text"] for row in chunks if row["type"] == "table"])}


def span_once(spec: dict) -> dict:
    state = CatalogState(ROOT / spec["corpus"], ROOT / spec["models"])
    max_chars = state.corpus.config["chunking"]["max_chars"]
    rows = []
    for doc in state.corpus.documents():
        folder = output_directory(state.corpus, doc["doc_id"], state.fingerprint)
        with gzip.open(folder / "docling.json.gz", "rt", encoding="utf-8") as stream:
            document = DoclingDocument.model_validate_json(stream.read())
        renderer = MarkdownDocSerializer(doc=document)
        for table in document.tables:
            if not any(cell.text.strip() for cell in table.data.table_cells):
                continue
            original = renderer.serialize(item=table).text
            caption = clean_text(table.caption_text(document))
            scores = {}
            for mode in ("docling", "span_once_keyed"):
                parts = table_parts(table, document, caption, max_chars, mode, original=original)
                scores[mode] = text_size(parts)
            rows.append({"doc_id": doc["doc_id"], "table_ref": table.self_ref, **scores})
    totals = defaultdict(Counter)
    for row in rows:
        for mode in ("docling", "span_once_keyed"):
            totals[mode].update(row[mode])
    return {"rows": rows, "totals": dict(totals), "demo_cached_markdown": state.corpus.config["chunking"].get("table_markdown", "docling")}


def page_keys(row: dict) -> set[tuple[str, int]]:
    return {(row["doc_id"], page) for page in row.get("pages") or [row["page"]]}


def retrieval_scores(questions: list[dict], facts: dict, chunks: list, rows: list[dict], targets: dict,
                     retrievers: dict, *, dates: dict | None = None) -> dict:
    indexed = {row["chunk_id"]: row for row in rows}
    result = {}
    for name, retriever in retrievers.items():
        decisions = []
        for question in questions:
            wanted = [facts[ident] for ident in question["gold"]]
            if not wanted:
                continue
            started = perf_counter()
            hits = [cid for cid, _ in retriever.search(question["question"], 5)]
            elapsed = perf_counter() - started
            hit_keys = set().union(*(page_keys(indexed[cid]) for cid in hits))
            gold_pages = set().union(*(targets[fact["id"]] for fact in wanted))
            fact_hits = [bool(targets[fact["id"]] & hit_keys) for fact in wanted]
            gold_docs = {doc for doc, _ in gold_pages}
            found_docs = {doc for doc, page in hit_keys & gold_pages}
            date_targets = question_dates(question["question"])
            metadata_ids = {cid for cid, date in (dates or {}).items() if date in date_targets}
            dated_gold = {cid for cid in metadata_ids if page_keys(indexed[cid]) & gold_pages}
            decisions.append({"id": question["id"], "kind": question["kind"], "hits": hits,
                              "query_seconds": elapsed,
                              "hit_at_5": any(fact_hits), "all_facts_at_5": all(fact_hits),
                              "fact_hits": sum(fact_hits), "gold_facts": len(wanted),
                              "gold_pages_recalled": len(hit_keys & gold_pages), "gold_pages": len(gold_pages),
                              "source_documents_recalled": len(found_docs), "gold_documents": len(gold_docs),
                              "gold_source_pages": sorted(gold_pages), "question_dates": sorted(date_targets),
                              "metadata_date_available": bool(metadata_ids), "metadata_date_gold_available": bool(dated_gold),
                              "metadata_date_chunk_count": len(metadata_ids), "metadata_date_gold_chunk_count": len(dated_gold)})
        totals = {key: [sum(row[key] for row in decisions), len(decisions)] for key in ("hit_at_5", "all_facts_at_5")}
        for numerator, denominator in (("fact_hits", "gold_facts"), ("gold_pages_recalled", "gold_pages"),
                                       ("source_documents_recalled", "gold_documents")):
            totals[numerator] = [sum(row[numerator] for row in decisions), sum(row[denominator] for row in decisions)]
        dated = [row for row in decisions if row["question_dates"]]
        totals["metadata_date_gold_available"] = [sum(row["metadata_date_gold_available"] for row in dated), len(dated)]
        result[name] = {"metrics": totals, "decisions": decisions, "total_questions": len(questions),
                        "answerable_questions": len(decisions), "chunks": len(chunks)}
    return result


class MetadataDateRouter:
    """Measurement-only DateRouter counterpart using the exported K1 chunk dates."""

    def __init__(self, index: BM25, dates: dict[str, str]):
        self.index = index
        self.chunks_by_date = defaultdict(set)
        for cid, date in dates.items():
            self.chunks_by_date[date].add(cid)

    def search(self, question: str, k: int):
        known = [date for date in question_dates(question) if date in self.chunks_by_date]
        allowed = set().union(*(self.chunks_by_date[date] for date in known)) if known else None
        return self.index.search(question, k, allowed)


def daily_retrieval(release: Path) -> dict:
    rows = [row for row in compare.rows(release, "chunks") if "dailyreport" in row["doc_id"]]
    chunks = load_chunks(sorted({row["doc_id"] for row in rows}), release / "chunks.jsonl")
    index = BM25(chunks)
    retrievers = {"bm25": index, "date_router_bm25": DateRouter(index, chunks)}
    metadata_dates = {row["chunk_id"]: normalize(row["context"]["report_date"]) for row in rows
                      if (row.get("context") or {}).get("report_date")}
    retrievers["metadata_date_bm25"] = MetadataDateRouter(index, metadata_dates)
    inferred = page_dates(chunks)
    metadata_pages = defaultdict(set)
    for row in rows:
        if row["chunk_id"] in metadata_dates:
            for page_key in page_keys(row):
                metadata_pages[page_key].add(metadata_dates[row["chunk_id"]])
    disagreements = [{"doc_id": doc, "page": page, "metadata_dates": sorted(dates),
                      "legacy_inferred_date": inferred.get((doc, page))}
                     for (doc, page), dates in sorted(metadata_pages.items())
                     if inferred.get((doc, page)) not in dates]
    by_appx = {row["doc_id"].split("-appx-")[1][:2]: row["doc_id"] for row in rows}
    results = {}
    for name in DAILY_SETS:
        gold = read_json(ROOT / "graphrag/gold" / f"{name}.json")
        facts = {fact["id"]: fact for fact in gold["facts"]}
        targets = {fact["id"]: {(by_appx[source["appx"]], source["page"]) for source in fact["sources"]} for fact in facts.values()}
        results[name] = retrieval_scores(gold["questions"], facts, chunks, rows, targets, retrievers, dates=metadata_dates)
        results[name]["empty_gold_date_controls"] = [
            {"id": question["id"], "question_dates": sorted(question_dates(question["question"])),
             "metadata_date_chunk_count": sum(date in question_dates(question["question"]) for date in metadata_dates.values()),
             "date_router_hits": [cid for cid, _ in retrievers["date_router_bm25"].search(question["question"], 5)]}
            for question in gold["questions"] if not question["gold"]]
    results["date_inventory"] = {"metadata_chunks": len(metadata_dates), "metadata_dates": len(set(metadata_dates.values())),
                                 "metadata_pages": len(metadata_pages), "track_b_inferred_pages": len(inferred),
                                 "legacy_metadata_disagreements": len(disagreements), "disagreements": disagreements}
    results["date_heading_examples"] = [
        {"chunk_id": row["chunk_id"], "doc_id": row["doc_id"], "page": row["page"],
         "section": row.get("section"), "context": row.get("context"), "text": row["text"][:500]}
        for row in rows if "-appx-27-" in row["doc_id"] and row["page"] == 1]
    return results


def cross_report_retrieval(release: Path) -> dict:
    gold = read_json(ROOT / "graphrag/gold/cross_report_probe.json")
    facts = {fact["id"]: fact for fact in gold["facts"]}
    rows = [row for row in compare.rows(release, "chunks") if row["doc_id"] in gold["documents"]]
    chunks = load_chunks(gold["documents"], release / "chunks.jsonl")
    mapping = {row["old_chunk_id"]: row for row in read_json(release / "legacy_chunk_ids.json")}
    targets = {fact["id"]: {(cid.split("#")[0], mapping[cid]["old_page"]) for cid in fact["chunks"]} for fact in facts.values()}
    index = BM25(chunks)
    results = retrieval_scores(gold["questions"], facts, chunks, rows, targets,
                               {"bm25": index, "well_router_bm25": WellRouter(index, chunks),
                                "per_well_bm25": WellRouter(index, chunks, per_well=True)})
    # Record exact remapped evidence alongside the page-level check for unmapped legacy chunks.
    for result in results.values():
        for decision in result["decisions"]:
            question = next(q for q in gold["questions"] if q["id"] == decision["id"])
            ids = {mapping[cid]["new_chunk_id"] for ident in question["gold"] for cid in facts[ident]["chunks"]
                   if mapping[cid]["new_chunk_id"]}
            decision["mapped_chunk_hit_at_5"] = bool(set(decision["hits"]) & ids)
        result["metrics"]["mapped_chunk_hit_at_5"] = [sum(d["mapped_chunk_hit_at_5"] for d in result["decisions"]), len(result["decisions"])]
    return results


def exact_value(value) -> str:
    normalized = normalize(value)
    try:
        return str(Decimal(normalized).normalize())
    except InvalidOperation:
        return normalized.casefold()


def cited_event_rows(release: Path, events: list[Event]) -> dict:
    """Check the cited chunk's table rows and exclusive row range against event fields."""
    chunks = {row["chunk_id"]: row for row in compare.rows(release, "chunks")}
    tables = {table["table_id"]: table for table in compare.rows(release, "tables")}
    proof = {}
    for event in events:
        matches = []
        for cid in event.chunks:
            chunk = chunks.get(cid)
            table = tables.get((chunk or {}).get("table_id"))
            if table is None or chunk.get("row_start") is None or chunk.get("row_end") is None:
                continue
            grid = table["grid"]
            npt = "NPT Code" in " ".join(grid[0])
            for index in range(chunk["row_start"], min(chunk["row_end"], len(grid))):
                row = grid[index]
                start, end, hours, depth = (3, 4, 5, 6) if npt else (0, 1, 2, 3)
                if len(row) <= depth or not TIME.fullmatch(row[start]) or not TIME.fullmatch(row[end]):
                    continue
                try:
                    hour_value, depth_value = float(row[hours].replace(",", "")), float(row[depth].replace(",", ""))
                except ValueError:
                    continue
                date = normalize(row[2]) if npt else normalize((chunk.get("context") or {}).get("report_date", ""))
                code = row[0] == event.npt_code if npt else len(row) > 4 and row[4] == event.code
                if (date == event.date and TIME_KEY(row[start]) == TIME_KEY(event.start)
                        and TIME_KEY(row[end]) == TIME_KEY(event.end) and hour_value == event.hours
                        and depth_value == event.end_md and code):
                    matches.append({"chunk_id": cid, "table_id": table["table_id"], "row_index": index})
        proof[event.date, event.start, event.end] = matches
    return proof


def event_replay(release: Path) -> dict:
    source = events_and_coverage(release)
    events = [Event(**event) for event in source["events"]]
    reference = [Event(**event) for event in read_json(ROOT / "graphrag/results/E28_events.json")["events"]]
    valid_chunks = {row["chunk_id"] for row in compare.rows(release, "chunks")}
    row_proofs = cited_event_rows(release, events)
    output = {}
    key = lambda event: (event.date, event.start, event.end)
    for name, recorded in EVENT_RUNS.items():
        gold = read_json(ROOT / "graphrag/gold" / f"{name}.json")
        facts = {fact["id"]: fact for fact in gold["facts"]}
        plans = {row["id"]: row for row in read_json(ROOT / "graphrag/results" / recorded)["rows"]}
        if set(plans) != {q["id"] for q in gold["questions"]}:
            raise ValueError(f"Recorded plans differ from {name}")
        decisions = []
        for question in gold["questions"]:
            ident = question["id"]
            plan = plans[ident]["plan"]
            expected = [facts[fact] for fact in question["gold"]]
            started = perf_counter()
            values, unit, text, matched = plan_value(plan, events)
            elapsed = perf_counter() - started
            _, _, reference_text, reference_matches = plan_value(plan, reference)
            if reference_text != plans[ident]["graph_result"]:
                raise ValueError(f"Recorded reference text differs for {name}/{ident}")
            status = "answered" if values else "not_found_in_graph"
            score = score_answer(question, expected, status, values)
            strict = ({exact_value(value) for value in values} == {exact_value(fact["value"]) for fact in expected})
            refs = {key(event) for event in reference_matches}
            selected = {key(event) for event in matched}
            citations = {cid for event in matched for cid in event.chunks}
            decisions.append({"id": ident, "kind": question["kind"], "plan": plan, "values": values, "unit": unit,
                              "plan_seconds": elapsed,
                              "text": text, "gold_values": [fact["value"] for fact in expected],
                              "gold_answer_correct": score["correct"], "gold_answer_strict": strict,
                              "recorded_text_equal": text == reference_text, "selected_event_keys": sorted(selected),
                              "reference_event_keys": sorted(refs), "matched_reference_rows": len(selected & refs),
                              "reference_rows": len(refs), "exact_event_selection": selected == refs,
                              "selected_rows": len(matched), "grounded_rows": sum(bool(e.chunks) and all(c in valid_chunks for c in e.chunks) for e in matched),
                              "row_supported_selected_rows": sum(bool(row_proofs[key(e)]) for e in matched),
                              "unsupported_row_event_keys": [key(e) for e in matched if not row_proofs[key(e)]],
                              "source_chunk_ids": sorted(citations), "all_sources_in_release": citations <= valid_chunks})
        metrics = {name: [sum(row[name] for row in decisions), len(decisions)] for name in (
            "gold_answer_correct", "gold_answer_strict", "recorded_text_equal", "exact_event_selection")}
        metrics["matched_reference_rows"] = [sum(row["matched_reference_rows"] for row in decisions), sum(row["reference_rows"] for row in decisions)]
        metrics["grounded_rows"] = [sum(row["grounded_rows"] for row in decisions), sum(row["selected_rows"] for row in decisions)]
        metrics["row_supported_selected_rows"] = [sum(row["row_supported_selected_rows"] for row in decisions),
                                                   sum(row["selected_rows"] for row in decisions)]
        output[name] = {"metrics": metrics, "decisions": decisions, "events": len(events), "builder_counts": source["builder_counts"],
                        "event_row_proofs": [{"event_key": list(event_key), "citations": proof} for event_key, proof in row_proofs.items()]}
    return output


def expanded_downstream(profiles: dict[str, Path], folder: Path) -> None:
    interventions = {name: OUT / f"components/{name}/release" for name in (
        "no_report_context", "no_ops_summary", "no_table_join", "no_upright_activity", "no_section_context")}
    outputs = {}
    for name, release in {**profiles, **interventions}.items():
        print(f"Expanded deterministic benchmarks for {name}", flush=True)
        started = perf_counter()
        outputs[name] = {"release": str(release), "release_sha256": file_sha256(release / "SHA256SUMS"),
                         "daily": daily_retrieval(release), "events": event_replay(release),
                         "cross_report": cross_report_retrieval(release)}
        outputs[name]["seconds"] = perf_counter() - started
    files = [ROOT / "graphrag/gold" / f"{name}.json" for name in (*DAILY_SETS, *EVENT_RUNS, "cross_report_probe")]
    files += [ROOT / "graphrag/results" / name for name in (*EVENT_RUNS.values(), "E28_events.json")]
    result = {"profiles": outputs, "inputs": {path.relative_to(ROOT).as_posix(): file_sha256(path) for path in files},
              "method": "Daily retrieval uses gold page alternatives in each release. DateRouter infers dates from "
              "chunk text/sections, while metadata availability uses context.report_date. The measurement-only "
              "metadata_date_bm25 router applies the same known-date/fallback policy using context.report_date; "
              "C0 has no metadata and therefore falls back to plain BM25. Cross-report targets "
              "use the release legacy map's old pages. Events replay frozen E28 plans, without planner or answer calls.",
              "llm_calls": 0, "generation_tokens": 0, "cost": 0}
    write_json(folder / "expanded_summary.json", result)
    lines = ["# Expanded deterministic Track B checks", "", result["method"], "",
             "| Profile | Daily BM25 hit@5 | Daily date-routed | Daily held-out BM25 | Daily held-out routed | "
             "Event strict answers | Event held-out strict answers | Cross-report BM25 page hit@5 | Cross-report per-well |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for name, row in outputs.items():
        scores = [row["daily"][ds][method]["metrics"]["hit_at_5"] for ds in DAILY_SETS for method in ("bm25", "date_router_bm25")]
        scores += [row["events"][ds]["metrics"]["gold_answer_strict"] for ds in EVENT_RUNS]
        scores += [row["cross_report"][method]["metrics"]["hit_at_5"] for method in ("bm25", "per_well_bm25")]
        lines.append(f"| {name} | " + " | ".join("/".join(map(str, score)) for score in scores) + " |")
    lines += ["", "[Per-question ranks, page/date coverage, event selection and grounding](expanded_summary.json)"]
    (folder / "expanded_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expanded-only", action="store_true", help="run daily/event/cross-report checks and component interventions")
    args = parser.parse_args()
    folder = OUT / "downstream"
    folder.mkdir(parents=True, exist_ok=True)
    profiles = dict(STAGES)
    raw = OUT / "parser/fast/demo_release"
    if (raw / "manifest.json").exists():
        profiles["c0_raw_docling"] = raw
    if args.expanded_only:
        expanded_downstream(profiles, folder)
        return 0
    rows = {}
    for name, release in profiles.items():
        out = folder / name
        out.mkdir(parents=True, exist_ok=True)
        rows[name] = {"compatibility_exit": compatibility(release, out), "release": str(release),
                      "event_metrics": events_and_coverage(release), "retrieval": retriever_metrics(release),
                      "size": chunk_size(release)}
    interventions = {name: events_and_coverage(OUT / f"components/{name}/release")
                     for name in ("no_ops_summary", "no_report_context")}
    join_off = OUT / "components/no_table_join/release"
    join_on = {row["chunk_id"]: row["text"] for row in compare.rows(FULL, "chunks") if row["type"] == "table"}
    join_off_text = {row["chunk_id"]: row["text"] for row in compare.rows(join_off, "chunks") if row["type"] == "table"}
    spec = read_json(SPEC)
    result = {"profiles": rows, "event_interventions": interventions, "span_once_keyed": span_once(spec),
              "join_ablation": {"off": chunk_size(join_off), "on": chunk_size(FULL),
                                "identical_table_chunk_texts_by_id": sum(join_on[key] == join_off_text[key]
                                                                        for key in join_on.keys() & join_off_text.keys())},
              "c4_vs_demo_v2": compare.summary(compare.compare(profiles["c4_demo_v2"], ROOT / spec["baseline"]))}
    write_json(folder / "summary.json", result)
    keys = ("Daily events", "All events", "NPT-labelled", "Daily context", "BM25 hit@5", "Question gold chunks", "Exact/near/unmapped")
    lines = ["# Deterministic Track B checks", "", "| Profile | " + " | ".join(keys) + " |", "|---|" + "---:|" * len(keys)]
    def ratio(pair):
        return "/".join(map(str, pair))
    for name, row in rows.items():
        e, r = row["event_metrics"], row["retrieval"]
        ids = r["legacy_map"]
        measures = (e["builder_counts"].get("from operations tables", 0), len(e["events"]), e["event_fields"]["npt_code"][0],
                    ratio(e["daily_context"]), ratio(r["hit_at_5"]), ratio(r["linked_question_gold_chunks"]),
                    ratio([ids[k] for k in ("exact", "near", "unmapped")]))
        lines.append(f"| [{name}]({name}/graphrag_compat.txt) | " + " | ".join(map(str, measures)) + " |")
    lines.extend(["", "[Per-question ranks, event rows and text size](summary.json)"])
    (folder / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
