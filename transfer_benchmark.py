"""Benchmark de transfert minimal pour vérifier les capacités apprises de Sentinel.

Le benchmark ne prétend pas mesurer une intelligence générale. Il vérifie que la
boucle active distingue une observation pauvre d'une observation riche et qu'elle
ne recompte pas deux fois la même observation.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from contextlib import chdir
from pathlib import Path
from typing import Any

from artifact_paths import report_path
from feedback_learning import AdaptiveFeedback
from learning_engine import LearningEngine
from provider_diagnostics import classify_provider_status


CASES = (
    "quality_discrimination",
    "feedback_deduplication",
    "provider_failure_diagnosis",
)


def _targeted_test_metrics(repo_root: Path, coverage_path: Path) -> dict[str, Any]:
    tests = [
        "tests/test_feedback_learning.py",
        "tests/test_autonomy_kernel.py",
        "tests/test_provider_diagnostics.py",
    ]
    if (repo_root / "tests" / "skills").is_dir():
        tests.append("tests/skills")
    coverage_targets = [
        "--cov=feedback_learning",
        "--cov=autonomy_kernel",
        "--cov=provider_diagnostics",
    ]
    if (repo_root / "src" / "skills").is_dir():
        coverage_targets.append("--cov=src.skills")
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        *coverage_targets,
        f"--cov-report=json:{coverage_path}",
        *tests,
    ]
    try:
        result = subprocess.run(
            command,
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        output = result.stdout + result.stderr
        passed = int(re.search(r"(\d+) passed", output).group(1)) if re.search(r"(\d+) passed", output) else 0
        failed = int(re.search(r"(\d+) failed", output).group(1)) if re.search(r"(\d+) failed", output) else 0
        total = passed + failed
        test_success_rate = passed / total if total else (1.0 if result.returncode == 0 else 0.0)
        coverage_rate = 0.0
        if coverage_path.exists():
            payload = json.loads(coverage_path.read_text(encoding="utf-8"))
            coverage_rate = max(
                0.0,
                min(1.0, float(payload.get("totals", {}).get("percent_covered", 0.0)) / 100.0),
            )
        return {
            "returncode": result.returncode,
            "passed": passed,
            "failed": failed,
            "test_success_rate": round(test_success_rate, 6),
            "code_coverage_rate": round(coverage_rate, 6),
            "output": output[-5000:],
        }
    except (OSError, subprocess.SubprocessError, ValueError, TypeError) as exc:
        return {
            "returncode": None,
            "passed": 0,
            "failed": 0,
            "test_success_rate": 0.0,
            "code_coverage_rate": 0.0,
            "output": str(exc),
        }


def _capability_bonus(repo_root: Path) -> float:
    skill_files = [
        path
        for path in (repo_root / "src" / "skills").glob("*.py")
        if path.name != "__init__.py"
    ]
    test_files = list((repo_root / "tests" / "skills").glob("test_*.py"))
    if skill_files and test_files:
        return 0.15
    if skill_files or test_files:
        return 0.05
    return 0.0


def run_transfer_benchmark(output_path: str | Path = report_path("transfer_benchmark_report.json")) -> dict[str, Any]:
    repo_root = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix="sentinel-transfer-") as directory:
        coverage_path = Path(directory) / "coverage.json"
        test_metrics = _targeted_test_metrics(repo_root, coverage_path)
        with chdir(directory):
            engine = LearningEngine()
            weak = engine.evaluate_threats({"source": "short"}, {})
            rich = engine.evaluate_threats(
                {"source_a": "A" * 1200, "source_b": "B" * 1200},
                {},
            )
            quality_passed = (
                rich["intelligence_score"] > weak["intelligence_score"]
                and rich["quality_metrics"]["content_quality"] > weak["quality_metrics"]["content_quality"]
            )

            feedback = AdaptiveFeedback(
                db_filename=Path("feedback.db"),
                state_filename=Path("feedback_state.json"),
                report_filename=Path("feedback_report.json"),
            )
            first = feedback.run_cycle(
                {"source": "stable observation " + "x" * 100},
                rich,
                {"source": "benchmark", "decision": "NO_CHANGE_NEEDED", "confidence": 0},
            )
            second = feedback.run_cycle(
                {"source": "stable observation " + "x" * 100},
                rich,
                {"source": "benchmark", "decision": "NO_CHANGE_NEEDED", "confidence": 0},
            )
            dedup_passed = first["decision"] == "PROMOTED" and second["decision"] == "NO_CHANGE_NEEDED"
            provider_diagnostic_passed = (
                classify_provider_status("EMPTY_CLOUDFLARE_RESPONSE") == "cooldown_empty_provider_and_fallback"
                and classify_provider_status("PROVIDER_ERROR:HTTP_429") == "respect_cooldown_and_fallback"
                and classify_provider_status("INVALID_MODEL_JSON") == "repair_once_then_cooldown"
            )

    cases = {
        "quality_discrimination": {"passed": quality_passed},
        "feedback_deduplication": {"passed": dedup_passed},
        "provider_failure_diagnosis": {"passed": provider_diagnostic_passed},
    }
    passed = sum(1 for item in cases.values() if item["passed"])
    test_success_rate = test_metrics["test_success_rate"]
    coverage_rate = test_metrics["code_coverage_rate"]
    capability_bonus = _capability_bonus(repo_root)
    composite_score = round(
        max(
            0.0,
            min(
                1.0,
                test_success_rate * 0.50
                + coverage_rate * 0.35
                + capability_bonus * 0.15,
            ),
        ),
        6,
    )
    report: dict[str, Any] = {
        "benchmark": "sentinel-transfer-v1",
        "cases": cases,
        "passed": passed,
        "total": len(CASES),
        "score": composite_score,
        "score_components": {
            "test_success_rate": test_success_rate,
            "code_coverage_rate": coverage_rate,
            "capability_bonus": capability_bonus,
            "test_metrics": {
                "passed": test_metrics["passed"],
                "failed": test_metrics["failed"],
                "returncode": test_metrics["returncode"],
            },
        },
        "transfer_verified": passed == len(CASES),
    }
    Path(output_path).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    print(json.dumps(run_transfer_benchmark(), ensure_ascii=False, indent=2))


__all__ = ["run_transfer_benchmark"]

