import pytest

from common.enums import AgentStatus, HazardStatus

from commander.constraints import ConstraintValidator

from tests.test_common import make_response_plan
from tests.test_negotiation import make_environment


def prepare_environment(
    modification=None,
    store=True,
):

    commander, _ = make_environment()

    plan = make_response_plan()

    if modification is not None:

        component, attribute, value = modification

        setattr(
            getattr(plan, component),
            attribute,
            value,
        )

    if store:

        for proposal in (
            plan.rescue,
            plan.vehicle,
            plan.route,
            plan.hospital,
        ):

            commander.state.add_proposal(
                proposal
            )

    validator = ConstraintValidator(
        registry=commander.registry,
        state=commander.state,
    )

    return commander, validator, plan


# ==============================================
# Test 1: Fully feasible plan
# ==============================================

def test_feasible_plan():

    commander, validator, plan = (
        prepare_environment()
    )

    result = validator.validate(plan)

    assert result.is_feasible
    assert result.violations == ()


# ==============================================
# Tests 2-11: Operational constraints
# ==============================================

@pytest.mark.parametrize(
    "modification, expected_violation",
    [
        (
            ("rescue", "ready", False),
            "rescue_team_not_ready",
        ),
        (
            ("vehicle", "available", False),
            "vehicle_not_available",
        ),
        (
            ("vehicle", "capacity", 0),
            "insufficient_vehicle_capacity",
        ),
        (
            ("hospital", "suitable", False),
            "hospital_not_suitable",
        ),
        (
            ("hospital", "available_beds", 0),
            "insufficient_hospital_capacity",
        ),
        (
            ("route", "feasible", False),
            "route_not_feasible",
        ),
        (
            ("route", "vehicle_id", "AMB-999"),
            "route_vehicle_mismatch",
        ),
        (
            ("route", "hospital_id", "HOSP-999"),
            "route_hospital_mismatch",
        ),
        (
            (
                "route",
                "pickup_route",
                ["WRONG-STATION", "ZONE-A"],
            ),
            "invalid_pickup_route_origin",
        ),
        (
            (
                "route",
                "transport_route",
                ["ZONE-A", "WRONG-HOSPITAL"],
            ),
            "invalid_transport_route_destination",
        ),
    ],
)
def test_operational_constraint_rejection(
    modification,
    expected_violation,
):

    commander, validator, plan = (
        prepare_environment(
            modification=modification
        )
    )

    result = validator.validate(plan)

    assert not result.is_feasible

    assert expected_violation in result.violations


# ==============================================
# Test 12: Unsafe environment
# ==============================================

def test_unsafe_scene_rejected():

    commander, validator, plan = (
        prepare_environment()
    )

    commander.update_hazard(
        plan.case_id,
        HazardStatus.UNSAFE,
        [],
    )

    result = validator.validate(plan)

    assert not result.is_feasible

    assert (
        "unsafe_patient_location"
        in result.violations
    )


# ==============================================
# Test 13: Already delivered patient
# ==============================================

def test_delivered_patient_rejected():

    commander, validator, plan = (
        prepare_environment()
    )

    commander.update_patient(
        plan.case_id,
        plan.patient_id,
        extracted=True,
        ready_for_transport=True,
        delivered=True,
    )

    result = validator.validate(plan)

    assert not result.is_feasible

    assert (
        "patient_already_delivered"
        in result.violations
    )


# ==============================================
# Test 14: Agent becomes unavailable
# ==============================================

def test_agent_status_change_rejected():

    commander, validator, plan = (
        prepare_environment()
    )

    commander.update_agent_status(
        "AMB-01",
        AgentStatus.BUSY,
    )

    result = validator.validate(plan)

    assert not result.is_feasible

    assert (
        "agent_not_available:AMB-01"
        in result.violations
    )


# ==============================================
# Test 15: Agent no longer registered
# ==============================================

def test_unknown_agent_rejected():

    commander, validator, plan = (
        prepare_environment()
    )

    commander.registry.unregister("HOSP-01")

    result = validator.validate(plan)

    assert not result.is_feasible

    assert (
        "unknown_agent:HOSP-01"
        in result.violations
    )


# ==============================================
# Test 16: Proposal modified after storage
# ==============================================

def test_modified_proposal_rejected():

    commander, validator, plan = (
        prepare_environment()
    )

    plan.hospital.available_beds = 99

    result = validator.validate(plan)

    assert not result.is_feasible

    assert (
        "modified_proposal:HOSP-01"
        in result.violations
    )


# ==============================================
# Test 17: Cross-conversation proposal
# ==============================================

def test_cross_conversation_proposal_rejected():

    commander, validator, plan = (
        prepare_environment()
    )

    plan.hospital.conversation_id = (
        "FOREIGN-CONVERSATION"
    )

    result = validator.validate(plan)

    assert not result.is_feasible

    assert (
        "proposal_conversation_mismatch:HOSP-01"
        in result.violations
    )


# ==============================================
# Test 18: Unregistered proposals
# ==============================================

def test_unknown_proposals_rejected():

    commander, validator, plan = (
        prepare_environment(store=False)
    )

    result = validator.validate(plan)

    assert not result.is_feasible

    assert (
        "unknown_proposal:HOSP-01"
        in result.violations
    )

    assert (
        "unknown_proposal:AMB-01"
        in result.violations
    )


# ==============================================
# Test 19: Unknown patient
# ==============================================

def test_unknown_patient_rejected():

    commander, validator, plan = (
        prepare_environment()
    )

    plan.patient_id = "UNKNOWN-PATIENT"

    result = validator.validate(plan)

    assert not result.is_feasible

    assert (
        "unknown_incident_or_patient"
        in result.violations
    )


# ==============================================
# Test 20: Invalid plan structure
# ==============================================

def test_invalid_plan_schema_rejected():

    commander, validator, plan = (
        prepare_environment()
    )

    plan.route.pickup_route.clear()

    result = validator.validate(plan)

    assert not result.is_feasible

    assert (
        "invalid_plan_schema"
        in result.violations
    )
