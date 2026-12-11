import json
import sqlite3

from feedback_learning import AdaptiveFeedback


def inputs(content="fresh security data"):
    return (
        {"github": content + " " + ("x" * 100), "arxiv": content + " " + ("x" * 100)},
        {"mutations_suggested": ["optimize_defense_github", "optimize_defense_arxiv"]},
        {"source": "Sentinel-Local-Intentional", "decision": "AUTOMATIC_VALIDATION"},
    )


def test_first_new_observation_promotes_and_persists(tmp_path):
    engine = AdaptiveFeedback(
        db_filename=tmp_path / "memory.db",
        state_filename=tmp_path / "state.json",
        report_filename=tmp_path / "report.json",
    )

    result = engine.run_cycle(*inputs())

    assert result["decision"] == "PROMOTED"
    assert result["changed"] is True
    assert result["candidate_score"] >= result["baseline_score"]
    assert (tmp_path / "state.json").exists()
    assert (tmp_path / "report.json").exists()
    state = json.loads((tmp_path / "state.json").read_text())
    assert state["successful_adaptations"] == 1
    assert state["policy"]["source_reliability"]["github"] > 0.5


def test_same_observation_is_not_counted_as_new_learning(tmp_path):
    engine = AdaptiveFeedback(
        db_filename=tmp_path / "memory.db",
        state_filename=tmp_path / "state.json",
        report_filename=tmp_path / "report.json",
    )
    first = engine.run_cycle(*inputs())
    second = engine.run_cycle(*inputs())

    assert first["decision"] == "PROMOTED"
    assert second["decision"] == "NO_CHANGE_NEEDED"
    assert second["changed"] is False
    state = json.loads((tmp_path / "state.json").read_text())
    assert state["successful_adaptations"] == 1
    assert state["total_cycles"] == 1


def test_memory_is_reused_for_a_new_observation(tmp_path):
    engine = AdaptiveFeedback(
        db_filename=tmp_path / "memory.db",
        state_filename=tmp_path / "state.json",
        report_filename=tmp_path / "report.json",
    )
    first = engine.run_cycle(*inputs("first observation"))
    second = engine.run_cycle(*inputs("second observation"))

    assert first["decision"] == "PROMOTED"
    assert second["decision"] == "PROMOTED"
    assert second["policy_after"]["source_reliability"]["github"] > first["policy_after"]["source_reliability"]["github"]


def test_policy_update_clamps_unsafe_threshold_before_learning(tmp_path):
    engine = AdaptiveFeedback(
        db_filename=tmp_path / "memory.db",
        state_filename=tmp_path / "state.json",
        report_filename=tmp_path / "report.json",
    )
    engine.state["policy"]["confidence_threshold"] = 0.99
    result = engine.run_cycle(*inputs("new observation"))

    assert result["decision"] == "PROMOTED"
    assert result["changed"] is True
    assert result["policy_after"]["confidence_threshold"] == 0.9


def test_state_counters_are_reconciled_from_sqlite(tmp_path):
    db_path = tmp_path / "memory.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE feedback_events (
                id INTEGER PRIMARY KEY,
                cycle_id TEXT,
                created_at TEXT,
                observation_hash TEXT,
                decision TEXT,
                baseline_score REAL,
                candidate_score REAL,
                hypothesis TEXT,
                details TEXT
            )
            """
        )
        connection.executemany(
            "INSERT INTO feedback_events (decision) VALUES (?)",
            [("PROMOTED",), ("PROMOTED",), ("REJECTED",)],
        )

    engine = AdaptiveFeedback(
        db_filename=db_path,
        state_filename=tmp_path / "state.json",
        report_filename=tmp_path / "report.json",
    )

    assert engine.state["total_cycles"] == 3
    assert engine.state["successful_adaptations"] == 2
    assert engine.state["rejected_adaptations"] == 1
