"""Hybrid Human-Gold + Calibrated LLM-as-a-Judge for Track B free-text and reasoning answers.

Usage:
    python -m graphrag.judge run --run E34_reasoning_probe_v1_cpu --profile qwen3-8b.local --out data/interim/judge_e34.json
    python -m graphrag.judge calibrate --verdicts data/interim/judge_e34.json --gold graphrag/gold/human_graded.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .client import ModelClient, load_profile, profile_endpoint
from .eval_stats import bootstrap_ci

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "factual_correctness": {"type": "integer", "minimum": 0, "maximum": 2},
        "groundedness": {"type": "integer", "minimum": 0, "maximum": 2},
        "completeness": {"type": "integer", "minimum": 0, "maximum": 2},
        "unsupported_claims": {"type": "integer", "minimum": 0},
        "verdict": {"type": "string", "enum": ["pass", "fail"]},
        "rationale": {"type": "string", "maxLength": 240},
    },
    "required": ["factual_correctness", "groundedness", "completeness", "unsupported_claims", "verdict", "rationale"],
    "additionalProperties": False,
}

JUDGE_SYSTEM = (
    "You are an impartial evaluator for drilling-report question answering. "
    "Score the candidate answer against the question, gold reference, and cited evidence only. "
    "factual_correctness: 0=wrong, 1=partial, 2=correct; "
    "groundedness: 0=unsupported, 1=partial, 2=fully supported by citations; "
    "completeness: 0=missing key part, 1=partial, 2=complete; "
    "unsupported_claims: count of claims not backed by evidence; "
    "verdict: pass if factual_correctness==2 and groundedness>=1 and unsupported_claims==0, else fail."
)


def _format_prompt(row: dict[str, Any]) -> str:
    q = row.get("question") or ""
    ans = row.get("answer_text") or str(row.get("values") or "")
    gold = row.get("expected") or row.get("gold") or ""
    cites = row.get("citations") or []
    return f"Question: {q}\nGold: {gold}\nCandidate answer: {ans}\nCitations: {json.dumps(cites, ensure_ascii=False)}"


def judge_run(
    run_path: Path,
    profile_spec: str,
    out_path: Path,
    limit: int | None = None,
    resume: bool = True,
) -> dict[str, Any]:
    """Run an LLM-as-a-Judge over a recorded Track B run file with per-question checkpointing."""
    data = json.loads(run_path.read_text(encoding="utf-8"))
    rows = data.get("rows") or []
    if limit is not None:
        rows = rows[:limit]
    existing: dict[str, dict[str, Any]] = {}
    if resume and out_path.is_file():
        prev = json.loads(out_path.read_text(encoding="utf-8"))
        for v in prev.get("verdicts", []):
            existing[str(v["id"])] = v

    profile = load_profile(profile_spec)
    answer_model = str(data.get("model") or (data.get("roles") or {}).get("answer", {}).get("model") or "")
    same_model_bias_warning = bool(answer_model and answer_model.lower() == str(profile["model"]).lower())
    client = ModelClient(profile_endpoint(profile), profile["model"])
    verdicts: list[dict[str, Any]] = []
    for row in rows:
        qid = str(row.get("id") or "")
        if qid in existing:
            verdicts.append(existing[qid])
            continue
        call = client.chat(
            [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": _format_prompt(row)}],
            schema=JUDGE_SCHEMA,
            max_tokens=200,
        )
        parsed = call.parsed if isinstance(call.parsed, dict) else {}
        verdict = {
            "id": qid,
            "factual_correctness": int(parsed.get("factual_correctness", 0)),
            "groundedness": int(parsed.get("groundedness", 0)),
            "completeness": int(parsed.get("completeness", 0)),
            "unsupported_claims": int(parsed.get("unsupported_claims", 0)),
            "verdict": parsed.get("verdict") if parsed.get("verdict") in ("pass", "fail") else "fail",
            "rationale": str(parsed.get("rationale", ""))[:240],
        }
        verdicts.append(verdict)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps({"run": str(run_path), "profile": profile_spec, "verdicts": verdicts}, indent=2),
                            encoding="utf-8")

    payload = {
        "run": str(run_path),
        "profile": profile_spec,
        "judge_model": profile["model"],
        "answer_model": answer_model or None,
        "same_model_bias_warning": same_model_bias_warning,
        "verdicts": verdicts,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def cohens_kappa(tp: int, fp: int, tn: int, fn: int) -> float:
    """Cohen's kappa for binary classification."""
    total = tp + fp + tn + fn
    if total == 0:
        return 0.0
    po = (tp + tn) / total
    p_yes = ((tp + fp) / total) * ((tp + fn) / total)
    p_no = ((tn + fn) / total) * ((tn + fp) / total)
    pe = p_yes + p_no
    if pe >= 1.0:
        return 0.0
    return (po - pe) / (1.0 - pe)


def rogan_gladen(raw_rate: float, sensitivity: float, specificity: float) -> float | None:
    """Rogan-Gladen bias-adjusted prevalence/pass rate; None when discrimination <= 0."""
    denom = sensitivity + specificity - 1.0
    if denom <= 0.0:
        return None
    est = (raw_rate + specificity - 1.0) / denom
    return max(0.0, min(1.0, est))


def calibrate(judge_verdicts: list[dict[str, Any]], human_gold: list[dict[str, Any]]) -> dict[str, Any]:
    """Calibrate LLM-as-a-Judge verdicts against a human-graded subset."""
    human_map = {str(h["id"]): (h.get("verdict") == "pass" or h.get("correct") is True) for h in human_gold}
    paired = [(v["verdict"] == "pass", human_map[str(v["id"])]) for v in judge_verdicts if str(v["id"]) in human_map]
    tp = sum(1 for j, h in paired if j and h)
    fp = sum(1 for j, h in paired if j and not h)
    tn = sum(1 for j, h in paired if not j and not h)
    fn = sum(1 for j, h in paired if not j and h)
    sens = tp / (tp + fn) if (tp + fn) else 0.0
    spec = tn / (tn + fp) if (tn + fp) else 0.0
    kappa = cohens_kappa(tp, fp, tn, fn)
    raw_pass_rate = sum(1 for v in judge_verdicts if v.get("verdict") == "pass") / len(judge_verdicts) if judge_verdicts else 0.0
    adj = rogan_gladen(raw_pass_rate, sens, spec)
    ci = bootstrap_ci([1.0 if (v.get("verdict") == "pass") else 0.0 for v in judge_verdicts]) if judge_verdicts else (0.0, 0.0)
    return {
        "n_calibrated": len(paired),
        "n_total_judged": len(judge_verdicts),
        "confusion": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        "kappa": round(kappa, 4),
        "sensitivity": round(sens, 4),
        "specificity": round(spec, 4),
        "raw_pass_rate": round(raw_pass_rate, 4),
        "rogan_gladen_pass_rate": round(adj, 4) if adj is not None else None,
        "raw_pass_ci": [round(ci[0], 4), round(ci[1], 4)],
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="score a recorded Track B run with an LLM judge")
    r.add_argument("--run", required=True, type=Path, help="path to run JSON")
    r.add_argument("--profile", required=True, help="model profile name or path")
    r.add_argument("--out", required=True, type=Path, help="output verdicts JSON")
    r.add_argument("--limit", type=int, help="optional max rows to judge")
    r.add_argument("--no-resume", action="store_true", help="ignore existing checkpoint")
    c = sub.add_parser("calibrate", help="calibrate judge verdicts against human-graded gold")
    c.add_argument("--verdicts", required=True, type=Path, help="judge verdicts JSON")
    c.add_argument("--gold", required=True, type=Path, help="human gold JSON (list or {'rows': [...]})")
    args = parser.parse_args(argv)
    if args.command == "run":
        out = judge_run(args.run, args.profile, args.out, limit=args.limit, resume=not args.no_resume)
        print(f"Judged {len(out['verdicts'])} rows -> {args.out}")
    else:
        vdata = json.loads(args.verdicts.read_text(encoding="utf-8"))
        gdata = json.loads(args.gold.read_text(encoding="utf-8"))
        gold_rows = gdata if isinstance(gdata, list) else (gdata.get("rows") or gdata.get("questions") or [])
        print(json.dumps(calibrate(vdata.get("verdicts", []), gold_rows), indent=2))


if __name__ == "__main__":
    main()
