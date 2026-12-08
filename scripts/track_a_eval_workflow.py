"""Case allocation and schema checks shared by the local and server evaluations."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from graph_builder.corpus import eval_gold
from scripts.run_track_a_judge import atomic_json


def allocate_cases(gold: dict, releases: list[eval_gold.Release]) -> list[list[str]]:
    """Assign each case to the first release containing its source, as the evaluator does."""
    by_digest = {}
    for index, release in enumerate(releases):
        for sha in release.by_sha:
            by_digest.setdefault(sha, index)
    batches = [[] for _ in releases]
    for case in gold["cases"]:
        index = by_digest.get(gold["sources"][case["source_key"]]["sha256"])
        if index is not None:
            batches[index].append(case["case_id"])
    return batches


def merge_judges(shards: list[Path], output: Path) -> dict:
    merged = None
    ids = set()
    for path in shards:
        document = json.loads(path.read_bytes())
        eval_gold.validate_schema(document, eval_gold.SCHEMA_JUDGE, "judge shard")
        metadata = {key: document[key] for key in ("schema_version", "judge", "gold")}
        if merged is None:
            merged = dict(metadata, verdicts=[])
        elif any(merged[key] != value for key, value in metadata.items()):
            raise ValueError("judge shards describe different gold or judges")
        for row in document["verdicts"]:
            if row["case_id"] in ids:
                raise ValueError(f"duplicate judge case {row['case_id']}")
            ids.add(row["case_id"])
            merged["verdicts"].append(row)
    if not merged:
        raise ValueError("no judge shards were produced")
    merged["verdicts"].sort(key=lambda row: row["case_id"])
    eval_gold.validate_schema(merged, eval_gold.SCHEMA_JUDGE, "merged judge")
    if output.suffix == ".jsonl":
        output.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=output.parent, prefix=".judge-", delete=False) as stream:
            staged = Path(stream.name)
            try:
                stream.write((json.dumps(merged, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
                stream.flush()
                os.fsync(stream.fileno())
                stream.close()
                staged.replace(output)
            finally:
                stream.close()
                staged.unlink(missing_ok=True)
    else:
        atomic_json(output, merged)
    return merged
