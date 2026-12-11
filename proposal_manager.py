"""Persistance locale des propositions d'évolution en attente d'approbation humaine."""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


class ProposalStore:
    def __init__(self, root: str | Path = ".") -> None:
        self.root = Path(root).resolve()
        self.db_filename = self.root / "sentinel_memory.db"
        self.proposals_dir = self.root / "artifacts" / "proposals"
        self._ensure_table()

    def _ensure_table(self) -> None:
        self.db_filename.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_filename) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS evolution_proposals (
                    proposal_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    baseline_score REAL,
                    candidate_score REAL,
                    repair_attempts INTEGER NOT NULL DEFAULT 0,
                    changed_files TEXT NOT NULL,
                    proposal_dir TEXT NOT NULL,
                    report TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS evolution_failures (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    cycle_id TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    error_output TEXT NOT NULL,
                    repair_attempts INTEGER NOT NULL,
                    report TEXT NOT NULL
                )
                """
            )
            connection.commit()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def create_proposal(
        self,
        *,
        cycle_id: str,
        baseline_score: float,
        candidate_score: float,
        repair_attempts: int,
        files: Mapping[str, str],
        report: Mapping[str, Any],
    ) -> dict[str, Any]:
        proposal_id = f"proposal-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}"
        proposal_dir = self.proposals_dir / proposal_id
        proposal_dir.mkdir(parents=True, exist_ok=True)
        metadata = {
            "proposal_id": proposal_id,
            "cycle_id": cycle_id,
            "created_at": self._now(),
            "status": "PENDING_APPROVAL",
            "baseline_score": float(baseline_score),
            "candidate_score": float(candidate_score),
            "repair_attempts": int(repair_attempts),
            "changed_files": sorted(files),
            "files": dict(files),
            "report": dict(report),
        }
        (proposal_dir / "proposal.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        with sqlite3.connect(self.db_filename) as connection:
            connection.execute(
                """
                INSERT INTO evolution_proposals
                (proposal_id, created_at, status, baseline_score, candidate_score,
                 repair_attempts, changed_files, proposal_dir, report)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    proposal_id,
                    metadata["created_at"],
                    "PENDING_APPROVAL",
                    float(baseline_score),
                    float(candidate_score),
                    int(repair_attempts),
                    json.dumps(sorted(files), ensure_ascii=False),
                    str(proposal_dir),
                    json.dumps(metadata, ensure_ascii=False, sort_keys=True),
                ),
            )
            connection.commit()
        return metadata

    def get_proposal(self, proposal_id: str) -> dict[str, Any] | None:
        with sqlite3.connect(self.db_filename) as connection:
            row = connection.execute(
                "SELECT report FROM evolution_proposals WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def update_status(self, proposal_id: str, status: str) -> bool:
        with sqlite3.connect(self.db_filename) as connection:
            row = connection.execute(
                "SELECT report, proposal_dir FROM evolution_proposals WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
            if row is None:
                return False
            metadata = json.loads(row[0])
            metadata["status"] = status
            cursor = connection.execute(
                "UPDATE evolution_proposals SET status = ?, report = ? WHERE proposal_id = ?",
                (status, json.dumps(metadata, ensure_ascii=False, sort_keys=True), proposal_id),
            )
            connection.commit()
            if cursor.rowcount == 1:
                Path(row[1], "proposal.json").write_text(
                    json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                return True
            return False

    def record_failure(
        self,
        *,
        cycle_id: str,
        reason: str,
        error_output: str,
        repair_attempts: int,
        report: Mapping[str, Any],
    ) -> None:
        with sqlite3.connect(self.db_filename) as connection:
            connection.execute(
                """
                INSERT INTO evolution_failures
                (created_at, cycle_id, reason, error_output, repair_attempts, report)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    self._now(),
                    cycle_id,
                    str(reason)[:1000],
                    str(error_output)[-12000:],
                    int(repair_attempts),
                    json.dumps(dict(report), ensure_ascii=False, sort_keys=True),
                ),
            )
            connection.commit()


__all__ = ["ProposalStore"]
