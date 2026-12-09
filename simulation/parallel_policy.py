"""Deterministic policy helpers, independent of the agent implementation."""
from dataclasses import replace


def hospital_first(ranked):
    """Prioritize minimum feasible patient-to-hospital travel time, then total response ETA.

    Only already-validated candidates are accepted here. This is not a
    geometric nearest-hospital rule, nor a bypass of reservations or triage.
    """
    ordered = sorted(ranked, key=lambda x: (x.plan.route.transport_eta, x.rank))
    return [replace(item, rank=i) for i,item in enumerate(ordered,1)]


def patient_order(patients):
    priority = {'critical': 0, 'high': 1, 'medium': 2, 'low': 3}
    return sorted((p for p in patients if not p.delivered),
                  key=lambda p: (priority[p.priority.value], p.patient_id))
