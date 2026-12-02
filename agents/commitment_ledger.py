"""Idempotent commitment bookkeeping for Member 3's operational agents.

Implements the agent side of the commitment contract (integration
contract v0.2, sections 11-15):

* Repeated commit requests with the same commitment_id never reserve twice.
* Repeated release requests are harmless.
* A release for an unknown commitment leaves a tombstone, so a delayed
  commit with that commitment_id can never activate it afterwards.
* A released or completed commitment can never be re-activated.

The ledger only records state. Each agent decides whether its own
resources allow a new commitment.
"""

from dataclasses import dataclass
from typing import Literal

from pydantic import JsonValue

from common.messages import AgentMessage

ACK_FIELDS = ("action", "commitment_id", "plan_id", "proposal_id")

CommitAction = Literal["commit", "release"]


class CommitmentRequestError(ValueError):
    """Raised when a commit or release payload is malformed."""


@dataclass(frozen=True)
class CommitmentRequest:
    """Validated identifiers taken from a commit or release message."""

    action: CommitAction
    commitment_id: str
    plan_id: str
    proposal_id: str
    plan: dict | None

    @property
    def acknowledgment(self) -> dict[str, JsonValue]:
        return {
            "action": self.action,
            "commitment_id": self.commitment_id,
            "plan_id": self.plan_id,
            "proposal_id": self.proposal_id,
        }


def parse_commitment_request(message: AgentMessage) -> CommitmentRequest:
    payload = message.payload
    action = payload.get("action")
    if action not in ("commit", "release"):
        raise CommitmentRequestError("Unsupported commitment action")

    values = {}
    for name in ("commitment_id", "plan_id", "proposal_id"):
        value = payload.get(name)
        if not isinstance(value, str) or not value.strip():
            raise CommitmentRequestError(f"Missing or invalid {name}")
        values[name] = value

    plan = payload.get("plan")
    if plan is not None and not isinstance(plan, dict):
        raise CommitmentRequestError("Plan must be a JSON object")

    return CommitmentRequest(action=action, plan=plan, **values)


def partial_acknowledgment(message: AgentMessage) -> dict[str, JsonValue]:
    """Echo whatever identifiers are present, for refusals of malformed requests."""
    return {
        name: message.payload[name]
        for name in ACK_FIELDS
        if name in message.payload
    }


@dataclass(frozen=True)
class LedgerEntry:
    commitment_id: str
    plan_id: str
    proposal_id: str
    case_id: str
    patient_id: str | None
    conversation_id: str


ClosedReason = Literal["released", "completed"]


class CommitmentLedger:
    """Active commitments plus tombstones for closed commitment IDs."""

    def __init__(self) -> None:
        self._active: dict[str, LedgerEntry] = {}
        self._closed: dict[str, ClosedReason] = {}

    # Queries

    def is_active(self, commitment_id: str) -> bool:
        return commitment_id in self._active

    def is_closed(self, commitment_id: str) -> bool:
        return commitment_id in self._closed

    def closed_reason(self, commitment_id: str) -> ClosedReason | None:
        return self._closed.get(commitment_id)

    def get(self, commitment_id: str) -> LedgerEntry:
        if commitment_id not in self._active:
            raise KeyError(f"Unknown active commitment: {commitment_id}")
        return self._active[commitment_id]

    def active(self) -> list[LedgerEntry]:
        return list(self._active.values())

    def __len__(self) -> int:
        return len(self._active)

    # Mutations

    def activate(self, entry: LedgerEntry) -> None:
        if entry.commitment_id in self._closed:
            raise ValueError("Closed commitments cannot be re-activated")
        existing = self._active.get(entry.commitment_id)
        if existing is not None and existing != entry:
            raise ValueError("Conflicting commitment for the same commitment ID")
        self._active[entry.commitment_id] = entry

    def matches(self, request: CommitmentRequest) -> bool:
        entry = self._active.get(request.commitment_id)
        return (
            entry is not None
            and entry.plan_id == request.plan_id
            and entry.proposal_id == request.proposal_id
        )

    def close(self, commitment_id: str, reason: ClosedReason = "released") -> LedgerEntry | None:
        """Close a commitment (or tombstone an unknown ID). Idempotent."""
        entry = self._active.pop(commitment_id, None)
        self._closed.setdefault(commitment_id, reason)
        return entry

    def snapshot(self) -> dict:
        return {
            "active": [entry.__dict__.copy() for entry in self._active.values()],
            "closed": [
                {"commitment_id": cid, "reason": reason}
                for cid, reason in self._closed.items()
            ],
        }
