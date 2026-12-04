"""Member 4 integration with the existing Commander.

    commander = Commander()
    member4 = Member4Integration.create(commander)
    ...add incidents, register other agents...
    await commander.coordinate_patient(case_id, patient_id)

    member4.hospital("HOSP-01").mark_full()      # capacity disruption
    await member4.flush()                        # outside any Commander operation
"""

from dataclasses import dataclass

from commander.core import Commander

from agents.flush_guard import FlushGuard
from agents.hospital.agent import HospitalAgent
from agents.hospital.models import DEFAULT_PROFILES, HospitalProfile
from agents.locations import DEFAULT_LOCATIONS, LocationConfig


@dataclass
class Member4Integration:
    commander: Commander
    hospitals: list[HospitalAgent]
    guard: FlushGuard

    @classmethod
    def create(
        cls,
        commander: Commander,
        locations: LocationConfig = DEFAULT_LOCATIONS,
        *,
        profiles: dict[str, HospitalProfile] | None = None,
    ) -> "Member4Integration":
        """Build one hospital per entry in ``locations.hospitals`` and register each.

        Every ID is checked before anything is registered, so a known ID
        conflict registers nothing.
        """
        profiles = profiles if profiles is not None else DEFAULT_PROFILES
        hospitals = []
        for hospital_id, location in locations.hospitals.items():
            template = profiles.get(hospital_id)
            if template is None:
                raise ValueError(f"No hospital profile for {hospital_id}")
            profile = HospitalProfile(
                hospital_id=hospital_id, location=location,
                total_beds=template.total_beds,
                accepted_priorities=template.accepted_priorities,
                urgent_reserve=template.urgent_reserve, name=template.name)
            hospitals.append(HospitalAgent.from_profile(profile, commander_id=commander.agent_id))

        taken = [h.agent_id for h in hospitals if commander.registry.exists(h.agent_id)]
        if taken:
            raise ValueError(f"Agent IDs already registered: {taken}")

        guard = FlushGuard(commander)
        guard.watch(*hospitals)
        for hospital in hospitals:
            hospital.update_sink = commander.process_update
            hospital.flush_guard = guard
            commander.register_agent(hospital)
        return cls(commander, hospitals, guard)

    def hospital(self, hospital_id: str) -> HospitalAgent:
        for hospital in self.hospitals:
            if hospital.agent_id == hospital_id:
                return hospital
        raise KeyError(f"Unknown hospital: {hospital_id}")

    async def flush(self) -> list:
        """Deliver every hospital's queued updates, in hospital order."""
        results = []
        for hospital in self.hospitals:
            results.extend(await hospital.flush_updates())
        return results

    def queued_updates(self) -> int:
        return sum(len(h.outbox) for h in self.hospitals)

    def snapshot(self) -> dict:
        return {
            "hospitals": [h.snapshot() for h in self.hospitals],
            "queued_updates": self.queued_updates(),
        }
