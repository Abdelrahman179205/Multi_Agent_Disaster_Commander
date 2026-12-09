"""Isolated contract tests: live authorization, not proposal capacity."""
from types import SimpleNamespace as N
import pytest
from simulation.hospital_dispatch_guard import check_destination, can_offer


def fixture():
    plan=N(plan_id='plan',case_id='case',patient_id='patient',conversation_id='conv',
           hospital=N(agent_id='H1',location='LOC-H1',proposal_id='offer'))
    c=N(agent='hospital',status='accepted',agent_id='H1',commitment_id='commit',
        reservation_id='bed',plan_id='plan',proposal_id='offer')
    r=N(commitment_id='commit',reservation_id='bed',plan_id='plan',proposal_id='offer',
        case_id='case',patient_id='patient',conversation_id='conv',state='held')
    h=N(agent_id='H1',location='LOC-H1',reservations={'commit':r},admitted={},in_service=True,
        total_beds=2,occupied_beds=1,held_beds=1,available_beds=0,
        ledger=N(is_active=lambda x:x=='commit',closed_reason=lambda x:None),
        is_suitable=lambda priority,beds:beds>0)
    m=N(plan_id='plan',case_id='case',patient_id='patient',hospital_id='H1',
        hospital_location='LOC-H1',transport_route=['X','LOC-H1'])
    return plan,h,c,r,m


def test_all_allocated_valid_existing_ticket_but_no_new_offer():
    p,h,c,r,m=fixture()
    assert check_destination(p,h,[c],m).authorized
    assert not can_offer(h,'critical')


@pytest.mark.parametrize('state',['revoked','released'])
def test_invalid_ticket_never_authorizes_travel(state):
    p,h,c,r,m=fixture();r.state=state;h.held_beds=0;h.total_beds=1
    assert not check_destination(p,h,[c],m).authorized
    assert not can_offer(h,'critical')


@pytest.mark.parametrize('field,wrong',[('patient_id','other'),('plan_id','other'),
    ('case_id','other'),('conversation_id','other'),('reservation_id','other'),('proposal_id','other')])
def test_exact_identity(field,wrong):
    p,h,c,r,m=fixture();setattr(r,field,wrong)
    assert not check_destination(p,h,[c],m).authorized


@pytest.mark.parametrize('change',[{'hospital_id':'H2'},{'hospital_location':'LOC-H2'},
    {'transport_route':['X','LOC-H2']},{'patient_id':'other'}])
def test_mission_destination_matches_ticket(change):
    p,h,c,r,m=fixture();m.__dict__.update(change)
    assert not check_destination(p,h,[c],m).authorized


def test_staffing_loss_even_before_revocation_update():
    p,h,c,r,m=fixture();h.total_beds=1
    assert not check_destination(p,h,[c],m).authorized


def test_no_service_or_inactive_ledger():
    p,h,c,r,m=fixture();h.in_service=False
    assert not check_destination(p,h,[c],m).authorized
    h.in_service=True;h.ledger.is_active=lambda x:False
    assert not check_destination(p,h,[c],m).authorized


def test_admitted_not_a_travel_ticket():
    p,h,c,r,m=fixture();r.state='admitted';h.admitted['patient']=N(case_id='case',reservation_id='bed')
    h.ledger.closed_reason=lambda x:'completed'
    check=check_destination(p,h,[c],m)
    assert check.admitted and not check.authorized


def test_new_offer_only_with_suitable_free_capacity():
    p,h,c,r,m=fixture();h.available_beds=1
    assert can_offer(h,'medium')
    h.in_service=False
    assert not can_offer(h,'medium')


def test_partial_staffing_loss_with_valid_hold_is_not_closed():
    from simulation.parallel_capacity import capacity_view
    r=capacity_view(dict(total_beds=1,occupied_beds=0,held_beds=1,available_beds=0),3,in_service=True)
    assert r['capacity_tone']=='reserved'
    assert r['bed_states']==['held','closed','closed']
