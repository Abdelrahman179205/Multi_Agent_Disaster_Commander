"""Live admission authorization. Proposal snapshots are never bed tokens.

Parallel City only: inspect the owning hospital's real reservation ledger.
A zero-free-bed hospital may honor existing valid reservations; a revoked
reservation may never authorize travel or admission. No mutation here.
"""
from dataclasses import dataclass, asdict


def value(x):
    return getattr(x, 'value', x)


@dataclass(frozen=True)
class DestinationCheck:
    hospital_id: str
    reservation_id: str | None = None
    authorized: bool = False
    reason: str = 'Missing live hospital reservation'
    admitted: bool = False

    def snapshot(self):
        return asdict(self)


def check_destination(plan, hospital, commitments, mission=None):
    """Match the exact accepted plan/commitment/reservation and vehicle destination.

    'authorized' permits normal travel and admission, never merely proximity.
    'admitted' permits reconciliation of an already recorded admission only.
    """
    hid = plan.hospital.agent_id
    def reject(reason, rid=None):
        return DestinationCheck(hid, rid, False, reason)
    if hospital.agent_id != hid or hospital.location != plan.hospital.location:
        return reject('Hospital identity or location mismatch')
    matches = [c for c in commitments if value(c.agent) == 'hospital' and c.status == 'accepted']
    if len(matches) != 1:
        return reject('No unique accepted hospital commitment')
    c = matches[0]
    cid, rid = str(c.commitment_id), c.reservation_id
    if c.agent_id != hid or str(c.plan_id) != str(plan.plan_id) or str(c.proposal_id) != str(plan.hospital.proposal_id) or not rid:
        return reject('Hospital commitment does not match the selected plan', rid)
    r = hospital.reservations.get(cid)
    if r is None or not all(str(getattr(r,k)) == str(v) for k,v in {
        'commitment_id':cid, 'reservation_id':rid, 'plan_id':plan.plan_id,
        'proposal_id':c.proposal_id, 'case_id':plan.case_id,
        'patient_id':plan.patient_id, 'conversation_id':plan.conversation_id,
    }.items()):
        return reject('Hospital reservation does not match this patient and plan', rid)
    if mission is not None:
        if (str(mission.plan_id) != str(plan.plan_id) or mission.patient_id != plan.patient_id
                or mission.case_id != plan.case_id or mission.hospital_id != hid
                or mission.hospital_location != hospital.location
                or (mission.transport_route and mission.transport_route[-1] != hospital.location)):
            return reject('Vehicle destination does not match the reserved hospital', rid)
    state = value(r.state)
    if state == 'admitted':
        a = hospital.admitted.get(plan.patient_id)
        if (a is not None and a.case_id == plan.case_id and a.reservation_id == rid
                and hospital.ledger.closed_reason(cid) == 'completed'):
            return DestinationCheck(hid, rid, False, 'Admission recorded; reconcile handover only', True)
        return reject('Admission record inconsistent', rid)
    if state != 'held':
        return reject(f'Bed reservation {state}; replacement required', rid)
    if not hospital.in_service:
        return reject('Hospital out of service; replacement required', rid)
    if not hospital.ledger.is_active(cid):
        return reject('Hospital reservation ledger is not active', rid)
    if hospital.held_beds < 1 or hospital.occupied_beds + hospital.held_beds > hospital.total_beds:
        return reject('Hospital no longer has staffed capacity for its reservations', rid)
    if plan.patient_id in hospital.admitted:
        return reject('Patient already admitted; duplicate admission prohibited', rid)
    return DestinationCheck(hid, rid, True, 'Bed reserved for this patient')


def can_offer(hospital, priority):
    """An offer for a NEW reservation must use actual current free capacity."""
    return bool(hospital.in_service and hospital.available_beds > 0
                and hospital.is_suitable(priority, hospital.available_beds))
