"""Truthful hospital capacity display for the Parallel City scenario.

Severity determines dispatch order. Every staffed, unreserved bed is usable
by a suitable patient; no hidden emergency reserve in this closed scenario.
"""

def capacity_view(snapshot, nominal_beds, *, in_service):
    """Keep physical beds visible even when staffed capacity is reduced."""
    occupied = snapshot['occupied_beds']
    held = snapshot['held_beds']
    free = snapshot['available_beds']
    staffed = snapshot['total_beds']
    physical = max(nominal_beds, staffed, occupied + held)
    if min(occupied, held, free, staffed) < 0:
        raise ValueError('Negative hospital capacity')
    if held > max(0, staffed - occupied):
        raise ValueError('Reservations exceed staffed capacity')
    expected_free = max(0, staffed - occupied - held) if in_service else 0
    if free != expected_free:
        raise ValueError('Available beds disagree with staffed capacity and reservations')
    unavailable = physical - occupied - held - free
    if not in_service:
        label, tone = 'OUT OF SERVICE', 'unavailable'
    elif free == 0 and held:
        # Reduced staffing can still honor existing reservations.
        label, tone = 'NO FREE BEDS', 'reserved'
    elif staffed < physical and free == 0:
        label, tone = 'CAPACITY LOST', 'unavailable'
    elif free == 0:
        label, tone = 'FULL', 'full'
    else:
        label, tone = 'AVAILABLE', 'available'
    return {'physical_beds': physical, 'staffed_beds': staffed,
            'unavailable_beds': unavailable, 'in_service': in_service,
            'capacity_label': label, 'capacity_tone': tone,
            'bed_states': (['occupied'] * occupied + ['held'] * held
                           + ['free'] * free + ['closed'] * unavailable)}


def hospital_reason(*, in_service, own_reserved, beds, suitable, reachable):
    if not in_service:
        return 'Hospital out of service'
    if beds <= 0:
        return 'No unreserved bed available'
    if not suitable:
        return 'Patient not eligible under hospital triage policy'
    if not reachable:
        return 'No open route'
    return 'Bed reserved for this patient' if own_reserved else 'Available for assignment'
