"""Proposal demo scene: collapsed building with a reported gas leak.

Step by step, each step flushed to the Commander so its trace shows the
sequence UNSAFE -> MITIGATING -> SAFE (ZONE-A cleared for rescue):

1. Incident reported: collapse at ZONE-A, gas leak, structural damage.
2. Victim reports arrive.
3. Mitigation starts on both hazards.
4. Gas is shut off and the structure is shored.
5. Entry route into ZONE-A is checked and ZONE-A is cleared.

After ``run_initial_mitigation`` the Commander can coordinate the patient.
``secondary_gas_leak`` is the disruption used to demonstrate replanning.
"""

from common.enums import PatientPriority
from common.models import Incident, Patient

from agents.incident_mitigation.integration import Member2Integration
from agents.incident_mitigation.models import HazardSeverity, HazardType

CASE_ID = "CASE-001"
INCIDENT_ZONE = "ZONE-A"
GAS_LEAK_ID = "HAZ-GAS-01"
COLLAPSE_ID = "HAZ-COLLAPSE-01"
ENTRY_ROUTE_ID = "ENTRY-A-NORTH"


def demo_incident(patients: int = 1) -> Incident:
    priorities = [PatientPriority.CRITICAL, PatientPriority.HIGH, PatientPriority.MEDIUM]
    return Incident(
        case_id=CASE_ID,
        description="Collapsed building with a reported gas leak",
        location=INCIDENT_ZONE,
        patients=[Patient(patient_id=f"PAT-{i + 1:03d}",
                          priority=priorities[min(i, len(priorities) - 1)],
                          location=INCIDENT_ZONE)
                  for i in range(patients)],
    )


async def run_initial_mitigation(member2: Member2Integration, *, patients: int = 1) -> list:
    """Drive the scene from the first report to a safe entry zone."""
    agent = member2.agent
    results = []
    incident = demo_incident(patients)
    member2.open_incident(incident, sim_time=0)

    agent.report_hazard(CASE_ID, HazardType.GAS_LEAK, [INCIDENT_ZONE], hazard_id=GAS_LEAK_ID,
                        severity=HazardSeverity.CRITICAL, description="Ruptured gas main",
                        sim_time=0)
    agent.report_hazard(CASE_ID, HazardType.STRUCTURAL_COLLAPSE, [INCIDENT_ZONE],
                        hazard_id=COLLAPSE_ID, description="Partial floor collapse",
                        sim_time=0)
    agent.add_entry_route(CASE_ID, ENTRY_ROUTE_ID, INCIDENT_ZONE, sim_time=0)
    for patient in incident.patients:
        agent.add_victim_report(CASE_ID, INCIDENT_ZONE, priority=patient.priority,
                                patient_id=patient.patient_id, sim_time=1)
    results += await member2.flush()

    agent.start_mitigation(CASE_ID, GAS_LEAK_ID, sim_time=2)
    agent.start_mitigation(CASE_ID, COLLAPSE_ID, sim_time=2)
    results += await member2.flush()

    agent.complete_mitigation(CASE_ID, GAS_LEAK_ID, sim_time=8)
    agent.complete_mitigation(CASE_ID, COLLAPSE_ID, sim_time=10)
    agent.clear_zone(CASE_ID, INCIDENT_ZONE, sim_time=11)
    results += await member2.flush()
    return results


async def secondary_gas_leak(member2: Member2Integration, *, sim_time: float = 15) -> list:
    """Disruption: the gas leak returns, so rescue entry must stop and plans replan."""
    member2.agent.escalate_hazard(CASE_ID, GAS_LEAK_ID, severity=HazardSeverity.CRITICAL,
                                  sim_time=sim_time)
    return await member2.flush()
