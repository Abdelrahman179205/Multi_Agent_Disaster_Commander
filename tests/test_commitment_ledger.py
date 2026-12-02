import pytest

from common.enums import AgentType, MessageType, TaskType
from common.messages import AgentMessage

from agents.commitment_ledger import (
    CommitmentLedger,
    CommitmentRequestError,
    LedgerEntry,
    parse_commitment_request,
    partial_acknowledgment,
)


def message(payload):
    return AgentMessage(
        conversation_id="CONV-1", case_id="CASE-001", patient_id="PAT-001",
        agent=AgentType.COMMANDER, agent_id="CMD-01",
        recipient=AgentType.EMERGENCY_VEHICLE, recipient_id="AMB-01",
        message_type=MessageType.ACCEPT, task=TaskType.PATIENT_TRANSPORT,
        payload=payload,
    )


def entry(cid="C-1", plan="P-1", proposal="X-1"):
    return LedgerEntry(cid, plan, proposal, "CASE-001", "PAT-001", "CONV-1")


def test_parse_valid_request_and_acknowledgment():
    request = parse_commitment_request(message({
        "action": "commit", "commitment_id": "C-1", "plan_id": "P-1",
        "proposal_id": "X-1", "reservation_id": None, "plan": {"a": 1}}))
    assert request.action == "commit"
    assert request.plan == {"a": 1}
    assert request.acknowledgment == {
        "action": "commit", "commitment_id": "C-1", "plan_id": "P-1", "proposal_id": "X-1"}


@pytest.mark.parametrize("payload", [
    {"action": "other", "commitment_id": "C", "plan_id": "P", "proposal_id": "X"},
    {"action": "commit", "plan_id": "P", "proposal_id": "X"},
    {"action": "commit", "commitment_id": " ", "plan_id": "P", "proposal_id": "X"},
    {"action": "commit", "commitment_id": "C", "plan_id": "P", "proposal_id": "X", "plan": "x"},
])
def test_parse_rejects_malformed_requests(payload):
    with pytest.raises(CommitmentRequestError):
        parse_commitment_request(message(payload))


def test_partial_acknowledgment_echoes_present_fields_only():
    assert partial_acknowledgment(message({"action": "commit", "plan_id": "P"})) == {
        "action": "commit", "plan_id": "P"}


def test_activation_is_idempotent_and_conflicts_rejected():
    ledger = CommitmentLedger()
    ledger.activate(entry())
    ledger.activate(entry())
    assert len(ledger) == 1
    with pytest.raises(ValueError):
        ledger.activate(entry(plan="P-2"))


def test_close_tombstones_and_blocks_reactivation():
    ledger = CommitmentLedger()
    assert ledger.close("UNKNOWN") is None
    assert ledger.is_closed("UNKNOWN")
    with pytest.raises(ValueError):
        ledger.activate(entry(cid="UNKNOWN"))

    ledger.activate(entry())
    assert ledger.close("C-1", "completed") == entry()
    assert ledger.close("C-1") is None          # repeated close is harmless
    assert ledger.closed_reason("C-1") == "completed"
    assert not ledger.is_active("C-1")
    assert ledger.snapshot()["active"] == []
