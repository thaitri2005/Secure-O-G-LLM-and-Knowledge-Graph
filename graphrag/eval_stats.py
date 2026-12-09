"""Statistical evaluation, error taxonomy, progressive ablation (B0-B5), and scale projection for Track B.

Zero LLM calls: operates purely on recorded run JSONs in `graphrag/results/`.
"""
from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np


def wilson_interval(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score confidence interval for a binomial proportion."""
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def bootstrap_ci(values: list[float], n_boot: int = 2000, seed: int = 42) -> tuple[float, float]:
    """Deterministic 95% percentile bootstrap confidence interval for the mean of `values`."""
    if not values:
        return (0.0, 0.0)
    arr = np.asarray(values, dtype=float)
    if len(arr) == 1:
        v = float(arr[0])
        return (v, v)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(n_boot, len(arr)))
    means = arr[idx].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return (float(lo), float(hi))


def _exact_binomial_two_sided(k: int, n: int) -> float:
    """Two-sided exact binomial p-value for p=0.5."""
    if n <= 0:
        return 1.0
    m = min(k, n - k)
    tail = sum(math.comb(n, i) for i in range(m + 1)) * (0.5 ** n)
    return min(1.0, 2.0 * tail)


def mcnemar_test(a_correct: list[bool], b_correct: list[bool]) -> dict[str, Any]:
    """Paired McNemar test comparing baseline `a_correct` vs candidate `b_correct`.

    Returns discordant counts (`b_wins`: A wrong & B right, `a_wins`: A right & B wrong),
    two-sided p-value, and paired accuracy difference (B - A) with 95% bootstrap CI.
    """
    if len(a_correct) != len(b_correct):
        raise ValueError("a_correct and b_correct must have the same length")
    n = len(a_correct)
    if n == 0:
        return {"n": 0, "b_wins": 0, "a_wins": 0, "diff": 0.0, "diff_ci": (0.0, 0.0), "p_value": 1.0}
    b_wins = sum(1 for a, b in zip(a_correct, b_correct) if (not a) and b)
    a_wins = sum(1 for a, b in zip(a_correct, b_correct) if a and (not b))
    discordant = b_wins + a_wins
    if discordant == 0:
        p_val = 1.0
    elif discordant <= 25:
        p_val = _exact_binomial_two_sided(b_wins, discordant)
    else:
        chi2 = ((abs(b_wins - a_wins) - 1.0) ** 2) / discordant
        p_val = math.erfc(math.sqrt(chi2 / 2.0))
    diffs = [float(int(bool(b)) - int(bool(a))) for a, b in zip(a_correct, b_correct)]
    diff_mean = sum(diffs) / n
    diff_ci = bootstrap_ci(diffs)
    return {
        "n": n,
        "b_wins": b_wins,
        "a_wins": a_wins,
        "diff": diff_mean,
        "diff_ci": diff_ci,
        "p_value": p_val,
    }


def classify_error(row: dict[str, Any]) -> str:
    """Categorize a single question row into an automated error taxonomy."""
    if row.get("correct"):
        return "right"
    rs = row.get("reasoning_score")
    if isinstance(rs, dict) and rs.get("unsupported_claims", 0) > 0:
        return "unsupported_claim"
    if row.get("retrieved_gold") is False:
        return "retrieval_miss"
    if row.get("rightly_routed") is False:
        return "routing_miss"
    if row.get("status") in ("not_stated", "not_found_in_graph"):
        return "abstention"
    if row.get("status") == "answered" or row.get("values") or row.get("no_wrong_values") is False:
        return "wrong_value"
    return "other"


def summarize_run(result: dict[str, Any]) -> dict[str, Any]:
    """Compute accuracy + 95% Wilson CI, citation support, error taxonomy, and efficiency metrics."""
    rows = result.get("rows") or []
    n = len(rows) or int(result.get("questions") or 0)
    k = sum(1 for r in rows if r.get("correct")) if rows else int(result.get("correct") or result.get("correct_total") or 0)
    ci_low, ci_high = wilson_interval(k, n)
    answered = [r for r in rows if r.get("status") == "answered"]
    answered_correct = sum(1 for r in answered if r.get("correct"))
    sel_acc = (answered_correct / len(answered)) if answered else None
    sel_ci = wilson_interval(answered_correct, len(answered)) if answered else (0.0, 0.0)
    wrong_vals = sum(1 for r in rows if r.get("no_wrong_values") is False)
    silent_wrong_rate = (wrong_vals / len(rows)) if rows else None
    silent_wrong_ci = wilson_interval(wrong_vals, len(rows)) if rows else (0.0, 0.0)
    cited_ok = sum(1 for r in answered if r.get("citations_supported") is True)
    no_wrong = sum(1 for r in rows if r.get("no_wrong_values") is True)
    taxonomy = Counter(classify_error(r) for r in rows)
    calls = sum(int(r.get("calls") or 1) for r in rows) if rows else 0
    prompt_toks = sum(int(r.get("prompt_tokens") or 0) + int(r.get("frame_prompt_tokens") or 0) for r in rows)
    comp_toks = sum(int(r.get("completion_tokens") or 0) + int(r.get("frame_completion_tokens") or 0) for r in rows)
    seconds = sum(float(r.get("seconds") or 0.0) + float(r.get("frame_seconds") or 0.0) for r in rows)
    return {
        "n": n,
        "correct": k,
        "accuracy": (k / n) if n else 0.0,
        "wilson_ci": (ci_low, ci_high),
        "answered": len(answered),
        "coverage": (len(answered) / n) if n else 0.0,
        "selective_accuracy": sel_acc,
        "selective_wilson_ci": sel_ci,
        "wrong_values": wrong_vals,
        "silent_wrong_value_rate": silent_wrong_rate,
        "silent_wrong_wilson_ci": silent_wrong_ci,
        "citations_supported_rate": (cited_ok / len(answered)) if answered else None,
        "no_wrong_values_rate": (no_wrong / len(rows)) if rows else None,
        "error_taxonomy": dict(taxonomy),
        "calls_per_q": (calls / len(rows)) if rows else None,
        "tokens_per_q": ((prompt_toks + comp_toks) / len(rows)) if rows else None,
        "seconds_per_q": (seconds / len(rows)) if rows else None,
    }


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def progressive_ablation(results_dir: Path) -> list[dict[str, Any]]:
    """Build the B0 -> B5 progressive ablation table from committed `graphrag/results/` files."""
    stages = [
        ("B0", "Plain BM25 + Qwen3-4B (no code checks)", "E14_answers_bm25_k5_qwen3-4b.json"),
        ("B1", "+ Code citation & value checks (4B)", "E15_answers_bm25_k5_qwen3-4b.json"),
        ("B2a", "+ Qwen3-8B on AK-3 (baseline)", "E17_answers_bm25_k5_qwen3-8b.json"),
        ("B2b", "+ Well routing across 3 reports (8B)", "E18_answers_three_wells-bm25_k5_qwen3-8b.json"),
        ("B3", "+ Validated well fact sheet (8B)", "E22_prototype_wells-bm25_k5_sheet-llm-tables_top3.json"),
        ("B4", "+ Event graph on held-out totals", "E28_heldout_graph.json"),
        ("B5", "+ 4-lane Coordinator (pooled 119q)", "E33_cpu_coordinator_pool.json"),
    ]
    out: list[dict[str, Any]] = []
    for stage_id, label, filename in stages:
        data = _load_json(results_dir / filename)
        if data is None:
            out.append({"stage": stage_id, "label": label, "file": filename, "present": False})
            continue
        summary = summarize_run(data)
        out.append({"stage": stage_id, "label": label, "file": filename, "present": True, **summary})
    return out


def project_scale_reliability(
    defect_rate: float,
    ci_low: float,
    ci_high: float,
    volumes: tuple[int, ...] = (1000, 10000, 100000),
) -> list[dict[str, Any]]:
    """Project expected defects and 95% bounds at target query volumes."""
    return [
        {
            "volume": v,
            "expected_defects": round(defect_rate * v, 1),
            "ci_low_defects": round(ci_low * v, 1),
            "ci_high_defects": round(ci_high * v, 1),
            "reliability_pct": round((1.0 - defect_rate) * 100.0, 2),
        }
        for v in volumes
    ]
