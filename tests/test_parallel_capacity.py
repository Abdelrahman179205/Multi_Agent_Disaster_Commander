import pytest
from simulation.parallel_capacity import capacity_view, hospital_reason


def view(staffed, occupied, held, free, nominal=3, in_service=True):
    return capacity_view(dict(total_beds=staffed, occupied_beds=occupied,
                              held_beds=held, available_beds=free), nominal,
                         in_service=in_service)


def test_free_last_bed_remains_visible():
    r = view(3, 2, 0, 1)
    assert r['bed_states'] == ['occupied', 'occupied', 'free']
    assert r['capacity_label'] == 'AVAILABLE'


def test_reserved_is_not_admitted():
    r = view(3, 1, 2, 0)
    assert r['bed_states'] == ['occupied', 'held', 'held']
    assert r['capacity_label'] == 'NO FREE BEDS'


def test_full_occupied():
    assert view(3, 3, 0, 0)['capacity_label'] == 'FULL'


def test_capacity_loss_retains_physical_slots():
    r = view(1, 1, 0, 0)
    assert r['bed_states'] == ['occupied', 'closed', 'closed']
    assert r['capacity_label'] == 'CAPACITY LOST'
    assert r['unavailable_beds'] == 2


def test_zero_staffed_beds_visible():
    assert view(0, 0, 0, 0)['bed_states'] == ['closed'] * 3


def test_out_of_service():
    assert view(3, 1, 0, 0, in_service=False)['bed_states'] == ['occupied', 'closed', 'closed']


def test_inconsistent_counters_rejected():
    with pytest.raises(ValueError): view(3, 1, 1, 2)
    with pytest.raises(ValueError): view(2, 1, 2, 0)


def test_own_reservation_reason():
    assert hospital_reason(in_service=True, own_reserved=True, beds=1, suitable=True, reachable=True) == 'Bed reserved for this patient'
    assert hospital_reason(in_service=True, own_reserved=False, beds=0, suitable=False, reachable=True) == 'No unreserved bed available'
