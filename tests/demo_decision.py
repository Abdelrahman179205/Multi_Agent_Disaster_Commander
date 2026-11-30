import asyncio

from tests.test_communication_integration import make_environment


async def main():

    commander, _, _ = make_environment()

    result = await commander.coordinate_patient(
        "CASE-001",
        "PAT-001",
    )

    print("=" * 60)
    print("MULTI-AGENT DISASTER COMMANDER")
    print("=" * 60)

    print("\nDecision:", result.status)

    if result.confirmed:

        plan = result.plan

        print("Case:", plan.case_id)
        print("Patient:", plan.patient_id)
        print("Rescue team:", plan.rescue.agent_id)
        print("Ambulance:", plan.vehicle.agent_id)
        print("Hospital:", plan.hospital.agent_id)
        print("Road agent:", plan.route.agent_id)

        print(
            "Estimated ETA:",
            plan.estimated_total_eta,
            "minutes",
        )

        print("\nRESOURCE COMMITMENTS")

        for commitment in commander.state.list_commitments(
            plan.plan_id
        ):

            print(
                commitment.agent_id,
                "->",
                commitment.status,
            )

            if commitment.reservation_id:
                print(
                    "Reservation:",
                    commitment.reservation_id,
                )

    else:

        print("Reason:", result.reason)

    print("\nCOORDINATION TRACE")

    for event in commander.trace.list_events():

        print(
            f"[{event.sequence}] "
            f"{event.event_type.value}: "
            f"{event.description}"
        )

    print("\n" + "=" * 60)
    print("DEMONSTRATION COMPLETE")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
