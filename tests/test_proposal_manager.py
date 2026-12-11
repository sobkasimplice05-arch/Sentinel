import json

from proposal_manager import ProposalStore


def test_proposal_is_persisted_as_pending_approval(tmp_path):
    store = ProposalStore(tmp_path)
    proposal = store.create_proposal(
        cycle_id="cycle-test",
        baseline_score=0.7,
        candidate_score=0.82,
        repair_attempts=1,
        files={"src/skills/cleanup.py": "def clean(value):\n    return value\n"},
        report={"hypothesis": "cleanup"},
    )

    assert proposal["status"] == "PENDING_APPROVAL"
    assert store.get_proposal(proposal["proposal_id"])["status"] == "PENDING_APPROVAL"
    assert json.loads(
        (tmp_path / "artifacts" / "proposals" / proposal["proposal_id"] / "proposal.json").read_text()
    )["status"] == "PENDING_APPROVAL"

    assert store.update_status(proposal["proposal_id"], "APPROVED") is True
    assert store.get_proposal(proposal["proposal_id"])["status"] == "APPROVED"
