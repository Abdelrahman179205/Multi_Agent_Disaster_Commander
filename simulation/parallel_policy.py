"""Deterministic policy helpers, independent of the agent implementation."""
from dataclasses import replace


def hospital_first(ranked, *, nearest_vehicle_tiebreak=True):
    """Prioritize minimum feasible patient-to-hospital travel time, then total response ETA.

    Only already-validated candidates are accepted here. This is not a
    geometric nearest-hospital rule, nor a bypass of reservations or triage.
    When total ETAs tie (pickup hidden behind extraction), prefer the closer
    ambulance (revised rule, 2026-12-20): it arrives with slack and is
    released sooner for the next patient.
    """
    if nearest_vehicle_tiebreak:
        key = lambda x: (x.plan.route.transport_eta, getattr(x, 'estimated_eta', 0),
                         getattr(x.plan.route, 'pickup_eta', 0), x.rank)
    else:
        key = lambda x: (x.plan.route.transport_eta, x.rank)
    ordered = sorted(ranked, key=key)
    return [replace(item, rank=i) for i,item in enumerate(ordered,1)]


def patient_order(patients):
    priority = {'critical': 0, 'high': 1, 'medium': 2, 'low': 3}
    return sorted((p for p in patients if not p.delivered),
                  key=lambda p: (priority[p.priority.value], p.patient_id))
