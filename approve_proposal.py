#!/usr/bin/env python3
"""Valide puis publie une proposition Sentinel approuvée par un humain."""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from proposal_manager import ProposalStore


ROOT = Path(__file__).resolve().parent


def _run(command: list[str], *, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)


def _validate_path(path: str) -> bool:
    relative = Path(path)
    return (
        not relative.is_absolute()
        and ".." not in relative.parts
        and (
            path in {"learning_engine.py", "feedback_learning.py", "autonomy_kernel.py", "data_collector.py"}
            or (path.startswith("src/skills/") and path.endswith(".py"))
            or (path.startswith("tests/skills/") and path.endswith(".py"))
        )
    )


def approve(proposal_id: str) -> int:
    store = ProposalStore(ROOT)
    proposal = store.get_proposal(proposal_id)
    if proposal is None:
        print(f"Proposal introuvable: {proposal_id}", file=sys.stderr)
        return 2
    if proposal.get("status") != "PENDING_APPROVAL":
        print(f"Statut invalide: {proposal.get('status')}", file=sys.stderr)
        return 2
    if _run(["git", "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip() != "main":
        print("Approval refusée: la branche courante doit être main.", file=sys.stderr)
        return 2
    if _run(["git", "diff", "--quiet"]).returncode != 0 or _run(["git", "diff", "--cached", "--quiet"]).returncode != 0:
        print("Approval refusée: changements suivis locaux non vide.", file=sys.stderr)
        return 2

    files = proposal.get("files", {})
    if not isinstance(files, dict) or not files or not all(_validate_path(path) for path in files):
        print("Approval refusée: fichiers proposés hors périmètre.", file=sys.stderr)
        return 2
    skill_modules = {path for path in files if path.startswith("src/skills/")}
    skill_tests = {path for path in files if path.startswith("tests/skills/test_")}
    expected_tests = {f"tests/skills/test_{Path(path).stem}.py" for path in skill_modules}
    if skill_modules and skill_tests != expected_tests:
        print("Approval refusée: nouveau skill sans test correspondant.", file=sys.stderr)
        return 2

    originals: dict[str, str | None] = {}
    commit_created = False
    published = False
    try:
        for path, content in files.items():
            destination = ROOT / path
            originals[path] = destination.read_text(encoding="utf-8") if destination.exists() else None
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(content, encoding="utf-8")

        tests = _run([sys.executable, "-m", "pytest", "-q"])
        if tests.returncode != 0:
            print(tests.stdout + tests.stderr, file=sys.stderr)
            store.update_status(proposal_id, "REJECTED_BY_APPROVAL_TEST")
            return 1

        staged = _run(["git", "add", *sorted(files)])
        if staged.returncode != 0:
            print(staged.stdout + staged.stderr, file=sys.stderr)
            return 1
        commit = _run(
            ["git", "commit", "-m", f"feat: approve {proposal_id}", "-m", "Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>"],
        )
        if commit.returncode != 0:
            print(commit.stdout + commit.stderr, file=sys.stderr)
            return 1
        commit_created = True
        push = _run(["git", "push", "origin", "main"])
        if push.returncode != 0:
            print(push.stdout + push.stderr, file=sys.stderr)
            store.update_status(proposal_id, "APPROVAL_PUSH_FAILED")
            return 1
        store.update_status(proposal_id, "APPROVED")
        published = True
        status_commit = _run(
            ["git", "add", "sentinel_memory.db"],
        )
        if status_commit.returncode == 0:
            status_commit = _run(
                ["git", "commit", "-m", f"chore: record approval {proposal_id}", "-m", "Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>"],
            )
        if status_commit.returncode == 0:
            status_commit = _run(["git", "push", "origin", "main"])
        if status_commit.returncode != 0:
            print(status_commit.stdout + status_commit.stderr, file=sys.stderr)
            return 1
        print(f"Proposal approuvée et publiée: {proposal_id}")
        return 0
    finally:
        if not published and not commit_created:
            for path, original in originals.items():
                destination = ROOT / path
                if original is None:
                    if destination.exists():
                        destination.unlink()
                else:
                    destination.write_text(original, encoding="utf-8")
                _run(["git", "restore", "--staged", "--worktree", "--", path])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("proposal_id")
    return approve(parser.parse_args().proposal_id)


if __name__ == "__main__":
    raise SystemExit(main())
