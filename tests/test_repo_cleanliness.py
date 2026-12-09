"""Zero-Agent-Trace gate for tracked and unignored Track A candidates."""
import unittest

from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
PATHS = (
    "docs/tracks/A-ingestion", ":(glob)configs/benchmarks/track_a_*", "configs/corpus",
    "src/graph_builder/corpus", ":(glob)scripts/*track_a*.py", ":(glob)scripts/*gold*.py",
    ":(glob)scripts/*ablation*.py", ":(glob)scripts/*agpl*.py", "scripts/evaluate_ops_tables.py",
    ":(glob)scripts/*cross_track*.py",
    "scripts/check_selection_citations.py", "scripts/run_demo_v3.py",
    "scripts/run_gpu_server_benchmarks.py", "scripts/run_local_holdout_eval.py", "scripts/spotcheck_local_holdout.py",
    "scripts/track_a_eval_workflow.py", "data/gold", "explorations/ingestion/experiments/scanned_page_ocr.py", ":(glob)tests/test_*",
    ":(exclude,glob)tests/test_graphrag*", ":(exclude,glob)tests/test_backend*",
    ":(exclude,glob)tests/test_platform*", ":(exclude,glob)tests/test_lightrag*",
    ":(exclude,glob)tests/test_track_[bc]_*", ":(exclude)tests/test_stub_model_server.py",
)
FORBIDDEN = (
    ".agents", ".kiro", ".track-a-private", "codex", "claude", "kiro", "antigravity", "chatgpt",
    "ai coding agent", "zeakoptimistic",
)
PATTERN = re.compile("|".join([*map(re.escape, FORBIDDEN), r"c:\\+users\\+"]), re.IGNORECASE)


def forbidden_matches(text: str) -> list[str]:
    return PATTERN.findall(text)


class RepoCleanlinessTests(unittest.TestCase):

    def test_literal_and_escaped_windows_paths(self):
        assert forbidden_matches(r"C:\Users\example") == ["C:\\Users\\"]
        assert forbidden_matches(r"c:\\users\\example") == ["c:\\\\users\\\\"]


    def test_zero_agent_trace(self):
        result = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *PATHS],
                                cwd=ROOT, capture_output=True, check=True)
        files = {ROOT / name for name in result.stdout.decode("utf-8").split("\0") if name}
        assert files
        hits = []
        for path in sorted(files):
            if not path.is_file() or path == Path(__file__).resolve():
                continue
            payload = path.read_bytes()
            encoding = "utf-16" if payload.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8"
            for number, line in enumerate(payload.decode(encoding, errors="replace").splitlines(), 1):
                matches = forbidden_matches(line)
                if matches:
                    hits.append(f"{path.relative_to(ROOT).as_posix()}:{number}: {', '.join(matches)}")
        assert not hits, "\n".join(hits)
