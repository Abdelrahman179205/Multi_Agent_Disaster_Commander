"""Hospital Agent (Member 4): unit tests plus integration with the real Commander.

Real in the integration tests: Commander, HOSP-01, HOSP-02, AMB-01, AMB-02, ROAD-01.
Mocked (not implemented yet by their owner): rescue (RES-01).
"""

from uuid import uuid4

import pytest

from common.enums import (
    AgentStatus,
    AgentType,
    HazardStatus,
    MessageType,
    PatientPriority,
    TaskStatus,
    TaskType,
)
from common.messages import AgentMessage
from common.models import (
    HospitalProposal,
    Incident,
    Patient,
    RescueProposal,
    ResponsePlan,
    RouteProposal,
    VehicleProposal,
)
from commander.core import Commander
from commander.updates import InvalidUpdateError

from agents.hospital import (
    HospitalAgent,
    HospitalError,
    Member4Integration,
    ReservationState,
)
from agents.member3_integration import Member3Integration
from tests.test_communication_integration import IntegratedMockAgent

CASE = "CASE-001"
H1 = "LOCATION-HOSP-01"


# ==================================================
# Helpers
# ==================================================

def hospital(total_beds=2, *, agent_id="HOSP-01", location=H1, urgent_reserve=1, **kwargs):
    return HospitalAgent(agent_id, location, total_beds=total_beds,
                         urgent_reserve=urgent_reserve, **kwargs)


def rfp(agent, *, patient_id="PAT-001", priority="critical", conversation_id="CONV-001",
        task=TaskType.HOSPITAL_RESERVATION, payload=None):
    return AgentMessage(
        conversation_id=conversation_id, case_id=CASE, patient_id=patient_id,
        agent=AgentType.COMMANDER, agent_id="CMD-01",
        recipient=AgentType.HOSPITAL, recipient_id=agent.agent_id,
        message_type=MessageType.REQUEST_FOR_PROPOSALS, task=task,
        payload=payload if payload is not None else
        {"patient_priority": priority, "pickup_location": "ZONE-A"},
    )


async def propose(agent, **kwargs):
    reply = await agent.handle_message(rfp(agent, **kwargs))
    assert reply.message_type == MessageType.PROPOSE, reply.payload
    return HospitalProposal.model_validate(reply.payload["proposal"]), reply


def plan_for(hospital_proposal: HospitalProposal) -> ResponsePlan:
    shared = dict(case_id=hospital_proposal.case_id, patient_id=hospital_proposal.patient_id,
                  conversation_id=hospital_proposal.conversation_id)
    return ResponsePlan(
        **shared,
        rescue=RescueProposal(**shared, agent_id="RES-01", ready=True, extraction_eta=10),
        vehicle=VehicleProposal(**shared, agent_id="AMB-01", available=True,
                                location="STATION-AMB-01", capacity=1),
        route=RouteProposal(
            **shared, agent_id="ROAD-01", vehicle_id="AMB-01",
            hospital_id=hospital_proposal.agent_id,
            pickup_route=["STATION-AMB-01", "ZONE-A"],
            transport_route=["ZONE-A", hospital_proposal.location],
            pickup_eta=6, transport_eta=8),
        hospital=hospital_proposal,
    )


def commitment_message(agent, plan, *, action="commit", commitment_id=None, proposal_id=None):
    return AgentMessage(
        conversation_id=plan.conversation_id, case_id=plan.case_id, patient_id=plan.patient_id,
        agent=AgentType.COMMANDER, agent_id="CMD-01",
        recipient=AgentType.HOSPITAL, recipient_id=agent.agent_id,
        message_type=MessageType.ACCEPT if action == "commit" else MessageType.INFORM,
        task=TaskType.HOSPITAL_RESERVATION,
        payload={
            "action": action,
            "commitment_id": commitment_id or str(uuid4()),
            "plan_id": str(plan.plan_id),
            "proposal_id": proposal_id or str(plan.hospital.proposal_id),
            "reservation_id": None,
            "plan": plan.model_dump(mode="json"),
        },
    )


def release_of(request):
    payload = {**request.payload, "action": "release"}
    return request.model_copy(update={
        "message_id": uuid4(), "message_type": MessageType.INFORM, "payload": payload})


def ack_fields(reply):
    return {k: reply.payload[k] for k in ("action", "commitment_id", "plan_id", "proposal_id")}


async def reserve(agent, patient_id, priority="critical"):
    """Propose then commit one patient. Returns (reply, request, plan)."""
    proposal, _ = await propose(agent, patient_id=patient_id, priority=priority,
                                conversation_id=f"CONV-{patient_id}")
    plan = plan_for(proposal)
    request = commitment_message(agent, plan)
    return await agent.handle_message(request), request, plan


# ==================================================
# 1. Proposals
# ==================================================

@pytest.mark.asyncio
async def test_proposal_reports_beds_and_does_not_reserve():
    agent = hospital(total_beds=3)
    proposal, reply = await propose(agent)
    assert proposal.available_beds == 3 and proposal.suitable
    assert proposal.location == H1 and proposal.agent_id == "HOSP-01"
    assert reply.capacity == 3                      # matches the proposal, as the Commander checks
    assert agent.available_beds == 3 and agent.held_beds == 0 and len(agent.ledger) == 0


@pytest.mark.asyncio
async def test_proposal_identity_matches_the_request():
    agent = hospital()
    request = rfp(agent, patient_id="PAT-009", conversation_id="CONV-XYZ")
    reply = await agent.handle_message(request)
    proposal = HospitalProposal.model_validate(reply.payload["proposal"])
    assert (proposal.case_id, proposal.patient_id, proposal.conversation_id) == (
        CASE, "PAT-009", "CONV-XYZ")
    assert reply.in_reply_to == request.message_id and reply.task == TaskType.HOSPITAL_RESERVATION


@pytest.mark.asyncio
async def test_full_hospital_offers_zero_beds():
    agent = hospital(total_beds=1)
    reply, _, _ = await reserve(agent, "PAT-001")
    assert reply.message_type == MessageType.ACCEPT
    proposal, reply = await propose(agent, patient_id="PAT-002")
    assert proposal.available_beds == 0 and reply.capacity == 0


@pytest.mark.asyncio
async def test_low_priority_cannot_take_the_urgent_reserve_bed():
    agent = hospital(total_beds=2, urgent_reserve=1)
    low, _ = await propose(agent, priority="low")
    assert low.available_beds == 2 and low.suitable
    await reserve(agent, "PAT-001", "low")          # leaves exactly the reserved bed
    low2, _ = await propose(agent, patient_id="PAT-002", priority="low")
    critical, _ = await propose(agent, patient_id="PAT-003", priority="critical")
    assert low2.available_beds == 1 and not low2.suitable
    assert critical.available_beds == 1 and critical.suitable


@pytest.mark.asyncio
async def test_commit_is_refused_when_the_hospital_became_unsuitable():
    agent = hospital(total_beds=2, urgent_reserve=1)
    first, _ = await propose(agent, patient_id="PAT-001", priority="low",
                             conversation_id="CONV-1")
    second, _ = await propose(agent, patient_id="PAT-002", priority="low",
                              conversation_id="CONV-2")
    assert first.suitable and second.suitable
    assert (await agent.handle_message(commitment_message(agent, plan_for(first)))
            ).message_type == MessageType.ACCEPT
    reply = await agent.handle_message(commitment_message(agent, plan_for(second)))
    assert reply.message_type == MessageType.REFUSE and "not suitable" in reply.payload["reason"]
    assert agent.held_beds == 1


@pytest.mark.asyncio
async def test_hospital_can_restrict_accepted_priorities():
    agent = hospital(accepted_priorities={PatientPriority.LOW, PatientPriority.MEDIUM})
    proposal, _ = await propose(agent, priority="critical")
    assert not proposal.suitable


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [{}, {"patient_priority": "urgent"}, {"patient_priority": 7}])
async def test_proposal_request_needs_a_valid_priority(payload):
    agent = hospital()
    reply = await agent.handle_message(rfp(agent, payload=payload))
    assert reply.message_type == MessageType.REFUSE and agent.available_beds == 2


@pytest.mark.asyncio
async def test_proposal_request_needs_a_patient_and_the_right_task():
    agent = hospital()
    no_patient = rfp(agent).model_copy(update={"patient_id": None})
    assert (await agent.handle_message(no_patient)).message_type == MessageType.REFUSE
    wrong_task = rfp(agent, task=TaskType.PATIENT_TRANSPORT)
    assert (await agent.handle_message(wrong_task)).message_type == MessageType.REFUSE


@pytest.mark.asyncio
async def test_message_for_another_hospital_is_rejected():
    agent = hospital()
    other = hospital(agent_id="HOSP-02")
    with pytest.raises(ValueError):
        await agent.handle_message(rfp(other))


@pytest.mark.asyncio
async def test_unavailable_hospital_offers_nothing_and_refuses_commits():
    agent = hospital()
    proposal, _ = await propose(agent)
    request = commitment_message(agent, plan_for(proposal))
    agent.report_status(AgentStatus.UNAVAILABLE, case_id=CASE)
    offer, _ = await propose(agent, patient_id="PAT-002")
    assert offer.available_beds == 0 and not offer.suitable
    reply = await agent.handle_message(request)
    assert reply.message_type == MessageType.REFUSE and agent.held_beds == 0


# ==================================================
# 2. Commitments: reserve a bed
# ==================================================

@pytest.mark.asyncio
async def test_commit_reserves_a_bed_and_returns_a_reservation_id():
    agent = hospital(total_beds=2)
    reply, request, _ = await reserve(agent, "PAT-001")
    assert reply.message_type == MessageType.ACCEPT
    assert ack_fields(reply) == {k: request.payload[k] for k in
                                 ("action", "commitment_id", "plan_id", "proposal_id")}
    assert isinstance(reply.payload["reservation_id"], str) and reply.payload["reservation_id"]
    assert agent.held_beds == 1 and agent.available_beds == 1
    assert agent.ledger.is_active(request.payload["commitment_id"])


@pytest.mark.asyncio
async def test_repeated_commit_returns_the_same_reservation_and_takes_one_bed():
    agent = hospital(total_beds=2)
    first, request, _ = await reserve(agent, "PAT-001")
    again = await agent.handle_message(request)
    replay = await agent.handle_message(request.model_copy(update={"message_id": uuid4()}))
    assert again.message_type == replay.message_type == MessageType.ACCEPT
    assert again.payload["reservation_id"] == replay.payload["reservation_id"] \
        == first.payload["reservation_id"]
    assert agent.held_beds == 1 and len(agent.reservations) == 1


@pytest.mark.asyncio
async def test_reservation_ids_are_unique_per_commitment():
    agent = hospital(total_beds=3)
    one, _, _ = await reserve(agent, "PAT-001")
    two, _, _ = await reserve(agent, "PAT-002")
    assert one.payload["reservation_id"] != two.payload["reservation_id"]


@pytest.mark.asyncio
async def test_full_hospital_refuses_the_commitment_with_matching_identifiers():
    agent = hospital(total_beds=1)
    await reserve(agent, "PAT-001")
    reply, request, _ = await reserve(agent, "PAT-002")
    assert reply.message_type == MessageType.REFUSE
    assert reply.payload["reason"] == "No bed available"
    assert ack_fields(reply)["commitment_id"] == request.payload["commitment_id"]
    assert "reservation_id" not in reply.payload
    assert agent.held_beds == 1 and not agent.ledger.is_active(request.payload["commitment_id"])


@pytest.mark.asyncio
async def test_two_patients_competing_for_the_last_bed_only_one_wins():
    agent = hospital(total_beds=1)
    first_offer, _ = await propose(agent, patient_id="PAT-001", conversation_id="CONV-1")
    second_offer, _ = await propose(agent, patient_id="PAT-002", conversation_id="CONV-2")
    assert first_offer.available_beds == second_offer.available_beds == 1   # both see the bed

    first = await agent.handle_message(commitment_message(agent, plan_for(first_offer)))
    second = await agent.handle_message(commitment_message(agent, plan_for(second_offer)))

    assert first.message_type == MessageType.ACCEPT
    assert second.message_type == MessageType.REFUSE
    assert agent.held_beds == 1 and agent.available_beds == 0
    assert [r.patient_id for r in agent.reservations.values()] == ["PAT-001"]


@pytest.mark.asyncio
async def test_last_bed_goes_to_the_patient_whose_commit_arrives_first():
    agent = hospital(total_beds=1)
    first_offer, _ = await propose(agent, patient_id="PAT-001", conversation_id="CONV-1")
    second_offer, _ = await propose(agent, patient_id="PAT-002", conversation_id="CONV-2")
    second = await agent.handle_message(commitment_message(agent, plan_for(second_offer)))
    first = await agent.handle_message(commitment_message(agent, plan_for(first_offer)))
    assert second.message_type == MessageType.ACCEPT and first.message_type == MessageType.REFUSE


@pytest.mark.asyncio
async def test_commit_with_an_unknown_proposal_is_refused():
    agent = hospital()
    proposal, _ = await propose(agent)
    request = commitment_message(agent, plan_for(proposal), proposal_id=str(uuid4()))
    reply = await agent.handle_message(request)
    assert reply.message_type == MessageType.REFUSE and agent.held_beds == 0


@pytest.mark.asyncio
async def test_commit_that_does_not_match_the_offered_patient_is_refused():
    agent = hospital()
    proposal, _ = await propose(agent, patient_id="PAT-001")
    request = commitment_message(agent, plan_for(proposal))
    forged = request.model_copy(update={"patient_id": "PAT-002"})
    assert (await agent.handle_message(forged)).message_type == MessageType.REFUSE
    assert agent.held_beds == 0


@pytest.mark.asyncio
async def test_commit_for_a_plan_that_selects_another_hospital_is_refused():
    agent = hospital()
    proposal, _ = await propose(agent)
    plan = plan_for(proposal)
    request = commitment_message(agent, plan)
    payload = {**request.payload,
               "plan": {**request.payload["plan"],
                        "hospital": {**request.payload["plan"]["hospital"],
                                     "agent_id": "HOSP-02"}}}
    reply = await agent.handle_message(request.model_copy(update={"payload": payload}))
    assert reply.message_type == MessageType.REFUSE and agent.held_beds == 0


@pytest.mark.asyncio
async def test_same_patient_cannot_hold_two_beds():
    agent = hospital(total_beds=3)
    first, _ = await propose(agent, conversation_id="CONV-1")
    second, _ = await propose(agent, conversation_id="CONV-1")
    await agent.handle_message(commitment_message(agent, plan_for(first)))
    reply = await agent.handle_message(commitment_message(agent, plan_for(second)))
    assert reply.message_type == MessageType.REFUSE and agent.held_beds == 1


@pytest.mark.asyncio
async def test_conflicting_commit_for_an_active_commitment_id_is_refused():
    agent = hospital(total_beds=2)
    reply, request, _ = await reserve(agent, "PAT-001")
    payload = {**request.payload, "plan_id": str(uuid4())}
    conflict = await agent.handle_message(request.model_copy(update={"payload": payload}))
    assert conflict.message_type == MessageType.REFUSE and agent.held_beds == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["commitment_id", "plan_id", "proposal_id"])
async def test_malformed_commit_is_refused(missing):
    agent = hospital()
    proposal, _ = await propose(agent)
    request = commitment_message(agent, plan_for(proposal))
    payload = {k: v for k, v in request.payload.items() if k != missing}
    reply = await agent.handle_message(request.model_copy(update={"payload": payload}))
    assert reply.message_type == MessageType.REFUSE and agent.held_beds == 0


@pytest.mark.asyncio
async def test_unsupported_message_types_are_refused():
    agent = hospital()
    proposal, _ = await propose(agent)
    request = commitment_message(agent, plan_for(proposal))
    odd = request.model_copy(update={"message_type": MessageType.PROPOSE})
    assert (await agent.handle_message(odd)).message_type == MessageType.REFUSE


# ==================================================
# 3. Release
# ==================================================

@pytest.mark.asyncio
async def test_release_frees_the_bed():
    agent = hospital(total_beds=1)
    _, request, _ = await reserve(agent, "PAT-001")
    assert agent.available_beds == 0
    reply = await agent.handle_message(release_of(request))
    assert reply.message_type == MessageType.ACCEPT and reply.payload["action"] == "release"
    assert agent.available_beds == 1 and agent.held_beds == 0
    assert agent.ledger.closed_reason(request.payload["commitment_id"]) == "released"


@pytest.mark.asyncio
async def test_repeated_release_is_harmless():
    agent = hospital(total_beds=2)
    _, request, _ = await reserve(agent, "PAT-001")
    await reserve(agent, "PAT-002")
    for _ in range(3):
        reply = await agent.handle_message(release_of(request))
        assert reply.message_type == MessageType.ACCEPT
    assert agent.held_beds == 1 and agent.available_beds == 1     # only one bed freed, once


@pytest.mark.asyncio
async def test_released_commitment_cannot_be_reactivated_by_a_delayed_commit():
    agent = hospital(total_beds=1)
    _, request, _ = await reserve(agent, "PAT-001")
    await agent.handle_message(release_of(request))
    late = await agent.handle_message(request.model_copy(update={"message_id": uuid4()}))
    assert late.message_type == MessageType.REFUSE and agent.held_beds == 0


@pytest.mark.asyncio
async def test_release_for_an_unknown_commitment_tombstones_it():
    agent = hospital(total_beds=1)
    proposal, _ = await propose(agent)
    request = commitment_message(agent, plan_for(proposal))
    release = await agent.handle_message(release_of(request))
    assert release.message_type == MessageType.ACCEPT
    late_commit = await agent.handle_message(request)
    assert late_commit.message_type == MessageType.REFUSE and agent.held_beds == 0


@pytest.mark.asyncio
async def test_release_with_mismatched_identifiers_is_refused_and_keeps_the_bed():
    agent = hospital(total_beds=1)
    _, request, _ = await reserve(agent, "PAT-001")
    payload = {**request.payload, "plan_id": str(uuid4())}
    reply = await agent.handle_message(
        release_of(request).model_copy(update={"payload": {**payload, "action": "release"}}))
    assert reply.message_type == MessageType.REFUSE and agent.held_beds == 1


@pytest.mark.asyncio
async def test_released_bed_can_be_reserved_by_the_next_patient():
    agent = hospital(total_beds=1)
    _, request, _ = await reserve(agent, "PAT-001")
    await agent.handle_message(release_of(request))
    reply, _, _ = await reserve(agent, "PAT-002")
    assert reply.message_type == MessageType.ACCEPT


# ==================================================
# 4. Handover
# ==================================================

@pytest.mark.asyncio
async def test_handover_turns_a_held_bed_into_an_occupied_bed():
    agent = hospital(total_beds=2)
    reply, request, _ = await reserve(agent, "PAT-001")
    admitted = agent.admit_patient("PAT-001", sim_time=42)
    assert admitted.reservation_id == reply.payload["reservation_id"]
    assert agent.occupied_beds == 1 and agent.held_beds == 0 and agent.available_beds == 1
    # The Commander's later release is a harmless no-op: the patient keeps the bed.
    ack = await agent.handle_message(release_of(request))
    assert ack.message_type == MessageType.ACCEPT and agent.occupied_beds == 1


@pytest.mark.asyncio
async def test_handover_needs_a_held_reservation():
    agent = hospital()
    with pytest.raises(HospitalError):
        agent.admit_patient("PAT-404")


@pytest.mark.asyncio
async def test_discharge_frees_an_occupied_bed():
    agent = hospital(total_beds=1)
    await reserve(agent, "PAT-001")
    agent.admit_patient("PAT-001")
    assert agent.available_beds == 0
    agent.discharge_patient("PAT-001")
    assert agent.available_beds == 1
    with pytest.raises(HospitalError):
        agent.discharge_patient("PAT-001")


# ==================================================
# 5. Capacity changes and revocation
# ==================================================

@pytest.mark.asyncio
async def test_capacity_drop_revokes_the_least_urgent_reservation_first():
    agent = hospital(total_beds=3)
    crit, _, _ = await reserve(agent, "PAT-CRIT", "critical")
    med, _, _ = await reserve(agent, "PAT-MED", "medium")
    assert agent.held_beds == 2

    updates = agent.set_total_beds(1, reason="staff_shortage")

    assert len(updates) == 1 and len(agent.outbox) == 1
    update = updates[0]
    assert update.payload == {"action": "reservation_revoked",
                              "reservation_id": med.payload["reservation_id"]}
    assert update.message_type == MessageType.STATUS_UPDATE and update.in_reply_to is None
    assert update.task == TaskType.HOSPITAL_RESERVATION
    assert update.agent == AgentType.HOSPITAL and update.agent_id == "HOSP-01"
    assert update.recipient == AgentType.COMMANDER and update.recipient_id == "CMD-01"
    assert (update.case_id, update.patient_id, update.conversation_id) == (
        CASE, "PAT-MED", "CONV-PAT-MED")
    by_patient = {r.patient_id: r.state for r in agent.reservations.values()}
    assert by_patient == {"PAT-CRIT": ReservationState.HELD, "PAT-MED": ReservationState.REVOKED}
    assert agent.held_beds == 1


@pytest.mark.asyncio
async def test_mark_full_revokes_every_held_reservation_but_keeps_admitted_patients():
    agent = hospital(total_beds=3)
    await reserve(agent, "PAT-001")
    agent.admit_patient("PAT-001")
    await reserve(agent, "PAT-002")
    await reserve(agent, "PAT-003")
    updates = agent.mark_full()
    assert sorted(u.patient_id for u in updates) == ["PAT-002", "PAT-003"]
    assert agent.occupied_beds == 1 and agent.held_beds == 0 and agent.available_beds == 0
    proposal, _ = await propose(agent, patient_id="PAT-004")
    assert proposal.available_beds == 0


@pytest.mark.asyncio
async def test_capacity_increase_or_fitting_decrease_revokes_nothing():
    agent = hospital(total_beds=2)
    await reserve(agent, "PAT-001")
    assert agent.set_total_beds(5) == [] and agent.set_total_beds(1) == []
    assert agent.outbox == [] and agent.available_beds == 0


@pytest.mark.asyncio
async def test_revoked_reservation_cannot_be_confirmed_again_but_can_be_released():
    agent = hospital(total_beds=1)
    _, request, _ = await reserve(agent, "PAT-001")
    agent.mark_full()
    repeat = await agent.handle_message(request.model_copy(update={"message_id": uuid4()}))
    assert repeat.message_type == MessageType.REFUSE
    release = await agent.handle_message(release_of(request))
    assert release.message_type == MessageType.ACCEPT
    assert agent.ledger.closed_reason(request.payload["commitment_id"]) == "released"
    assert agent.held_beds == 0


@pytest.mark.asyncio
async def test_invalid_capacity_is_rejected():
    agent = hospital()
    for bad in (-1, 1.5, True, "3"):
        with pytest.raises(ValueError):
            agent.set_total_beds(bad)
    assert agent.total_beds == 2


def test_report_status_needs_a_case_and_queues_an_agent_status_update():
    agent = hospital()
    with pytest.raises(HospitalError):
        agent.report_status(AgentStatus.UNAVAILABLE)
    update = agent.report_status(AgentStatus.UNAVAILABLE, case_id=CASE)
    assert update.payload == {"action": "agent_status", "status": "unavailable"}
    assert update.status == AgentStatus.UNAVAILABLE and agent.status == AgentStatus.UNAVAILABLE


# ==================================================
# 6. Delivering updates
# ==================================================

@pytest.mark.asyncio
async def test_flush_delivers_updates_in_order_and_empties_the_outbox():
    delivered = []

    async def sink(message):
        delivered.append(message)
        return "ok"

    agent = hospital(total_beds=2, update_sink=sink)
    await reserve(agent, "PAT-001")
    await reserve(agent, "PAT-002")
    agent.mark_full()
    queued = list(agent.outbox)
    assert len(queued) == 2
    assert await agent.flush_updates() == ["ok", "ok"]
    assert delivered == queued and agent.outbox == []


@pytest.mark.asyncio
async def test_failed_delivery_stays_queued_for_a_retry():
    calls = {"n": 0}

    async def flaky(message):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("down")
        return "ok"

    agent = hospital(total_beds=1, update_sink=flaky)
    await reserve(agent, "PAT-001")
    agent.mark_full()
    with pytest.raises(ConnectionError):
        await agent.flush_updates()
    assert len(agent.outbox) == 1
    assert await agent.flush_updates() == ["ok"] and agent.outbox == []


@pytest.mark.asyncio
async def test_update_rejected_by_the_commander_does_not_block_the_queue():
    async def sink(message):
        raise InvalidUpdateError("Unknown reservation for this case, patient and conversation")

    agent = hospital(total_beds=1, update_sink=sink)
    await reserve(agent, "PAT-001")
    agent.mark_full()
    await agent.flush_updates()
    assert agent.outbox == [] and len(agent.rejected_updates) == 1


@pytest.mark.asyncio
async def test_flush_without_a_sink_fails_loudly():
    agent = hospital()
    with pytest.raises(RuntimeError):
        await agent.flush_updates()


# ==================================================
# 7. Snapshot
# ==================================================

@pytest.mark.asyncio
async def test_snapshot_is_json_serialisable_and_consistent():
    import json

    agent = hospital(total_beds=3)
    await reserve(agent, "PAT-001")
    await reserve(agent, "PAT-002")
    agent.admit_patient("PAT-001")
    snap = json.loads(json.dumps(agent.snapshot()))
    assert (snap["total_beds"], snap["occupied_beds"], snap["held_beds"],
            snap["available_beds"]) == (3, 1, 1, 1)
    assert {r["state"] for r in snap["reservations"]} == {"admitted", "held"}
    assert any(e["event"] == "patient_handover" for e in snap["history"])


# ==================================================
# 8. Integration with the real Commander
# ==================================================

CASE_PATIENT = "PAT-001"


def environment(patients=(("PAT-001", "critical"),)):
    commander = Commander()
    member3 = Member3Integration.create(commander)
    member4 = Member4Integration.create(commander)
    commander.register_agent(IntegratedMockAgent("RES-01", AgentType.RESCUE))
    commander.add_incident(Incident(
        case_id=CASE, description="Building collapse", location="ZONE-A",
        patients=[Patient(patient_id=pid, priority=prio, location="ZONE-A")
                  for pid, prio in patients]))
    commander.update_hazard(CASE, HazardStatus.SAFE, ["ZONE-A"])
    return commander, member3, member4


def flat(results):
    return [r for batch in results for r in batch]


def test_integration_registers_two_hospitals_once():
    commander, _, member4 = environment()
    assert [h.agent_id for h in member4.hospitals] == ["HOSP-01", "HOSP-02"]
    for hospital_agent in member4.hospitals:
        assert commander.registry.get(hospital_agent.agent_id) is hospital_agent
        assert hospital_agent.location in ("LOCATION-HOSP-01", "LOCATION-HOSP-02")
    with pytest.raises(ValueError):
        Member4Integration.create(commander)


@pytest.mark.asyncio
async def test_commander_confirms_a_plan_with_a_real_bed_reservation():
    commander, _, member4 = environment()
    result = await commander.coordinate_patient(CASE, CASE_PATIENT)
    assert result.confirmed, result.reason

    chosen = member4.hospital(result.plan.hospital.agent_id)
    commitment = next(c for c in commander.state.list_commitments(result.plan.plan_id)
                      if c.agent == AgentType.HOSPITAL)
    assert commitment.status == "accepted" and commitment.reservation_id
    assert chosen.held_beds == 1
    assert [r.reservation_id for r in chosen.reservations.values()] == [commitment.reservation_id]
    other = next(h for h in member4.hospitals if h is not chosen)
    assert other.held_beds == 0                       # proposals alone never reserve


@pytest.mark.asyncio
async def test_full_hospital_after_confirmation_triggers_a_replan_to_the_other_hospital():
    commander, _, member4 = environment()
    first = await commander.coordinate_patient(CASE, CASE_PATIENT)
    assert first.confirmed, first.reason
    old = member4.hospital(first.plan.hospital.agent_id)
    other = next(h for h in member4.hospitals if h is not old)

    old.mark_full()
    results = flat(await member4.flush())

    assert [r.status for r in results] == ["replanned"], results
    new_plan = results[0].plan
    assert new_plan.hospital.agent_id == other.agent_id
    assert results[0].old_plan_id == first.plan.plan_id
    assert old.held_beds == 0 and old.available_beds == 0
    assert other.held_beds == 1
    # The old reservation was released through the normal release exchange.
    assert all(r.state != ReservationState.HELD for r in old.reservations.values())
    assert member4.queued_updates() == 0


@pytest.mark.asyncio
async def test_both_hospitals_full_leaves_the_patient_blocked_not_assigned():
    commander, _, member4 = environment()
    first = await commander.coordinate_patient(CASE, CASE_PATIENT)
    assert first.confirmed, first.reason
    for hospital_agent in member4.hospitals:
        hospital_agent.mark_full()
    results = flat(await member4.flush())
    assert results and all(r.status != "replanned" for r in results)
    assert all(h.held_beds == 0 for h in member4.hospitals)


@pytest.mark.asyncio
async def test_two_patients_never_share_the_last_bed_with_real_agents():
    commander, _, member4 = environment(patients=(("PAT-001", "critical"),
                                                  ("PAT-002", "critical")))
    # Leave exactly one bed in the whole system.
    member4.hospital("HOSP-01").set_total_beds(1)
    member4.hospital("HOSP-02").set_total_beds(0)

    one = await commander.coordinate_patient(CASE, "PAT-001")
    two = await commander.coordinate_patient(CASE, "PAT-002")

    assert one.confirmed and not two.confirmed
    assert member4.hospital("HOSP-01").held_beds == 1
