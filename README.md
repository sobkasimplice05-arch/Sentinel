# Sentinel v3.0

[![Sentinel CI](https://github.com/sobkasimplice05-arch/Sentinel/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/sobkasimplice05-arch/Sentinel/actions/workflows/tests.yml)

Sentinel is a Python-based autonomous AI orchestration system designed for controlled self-evaluation, learning, feedback, and source evolution. It combines a multi-model routing layer with persistent memory, measurable experiments, and guarded promotion of changes.

## What Sentinel Demonstrates

- **Autonomous orchestration:** observation, planning, execution, feedback, and persistence.
- **Controlled evolution:** candidates are compiled, tested, benchmarked, and promoted only when validation succeeds.
- **Persistent memory:** SQLite stores learning history and state across cycles.
- **Provider resilience:** multiple model providers, cooldowns, diagnostics, retries, and fallback behavior.
- **Auditability:** each cycle produces structured reports and an evidence trail.
- **Operational automation:** scheduled GitHub Actions run validation and evolution cycles.

## Architecture

```text
External sources
      |
      v
Data Collector -> Learning Engine -> AI Matrix
      |                 |               |
      +-----------------+---------------+
                        |
                        v
        Feedback + Autonomy Kernels
                        |
                        v
       Evolution Lab + Transfer Benchmark
                        |
                        v
      Guarded Self-Modification / Source Evolution
                        |
                        v
   SQLite Memory + Structured Reports
```

Core modules include:

- `sentinel_v3_core.py`: cycle orchestrator.
- `agent_general_kernel.py`: persistent objective and capability loop.
- `autonomy_kernel.py`: controlled strategy and next-action planning.
- `feedback_learning.py`: baseline comparison and policy adaptation.
- `evolution_lab.py`: experiment recording and promotion invariants.
- `self_modification.py`: constrained source patch generation and validation.
- `source_evolution_curriculum.py`: deterministic capability evolution.
- `provider_diagnostics.py`: provider failure classification and recovery.
- `transfer_benchmark.py`: measurable transfer validation.
- `memory_manager.py`: transactional SQLite persistence.

## Test and Validation Architecture

The repository uses a layered validation strategy:

1. **Syntax validation:** `python -m py_compile` checks the orchestration and evolution modules.
2. **Unit and integration tests:** `pytest` exercises the kernels, routing, quality gates, memory, and complete system.
3. **Full non-regression suite:** scheduled workflows run the complete test suite before an evolution cycle.
4. **Measurable promotion:** generated code must produce a non-empty diff, pass validation, and improve its baseline score.
5. **Artifact publication:** GitHub Actions uploads cycle reports and state evidence for auditability.

The CI workflow runs on pushes and pull requests to `main`. The 15-minute and hourly evolution workflows also run the compile checks and full test suite before executing a learning cycle.

## Generated Artifacts

Runtime reports and logs are organized under:

```text
artifacts/
  reports/   # JSON state, reports, and daily summaries
  logs/      # runtime and service logs
```

Generated artifact files are ignored by Git while the existing tracked evidence remains available for review.

## Local Setup

Requirements:

- Python 3.12+
- `requests`
- `loguru`
- `pytest`

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
pytest -q
```

Run a complete evolution cycle locally:

```bash
python sentinel_v3_core.py
```

## Repository Status

The `main` branch is continuously validated by GitHub Actions. The badge above reflects the current status of the `tests.yml` workflow.
