"""Pure navigation checks shared by the presentation scheduler and its tests."""
from math import isfinite


def next_edge(network, location, remaining):
    """Return exactly one legal directed edge and its simulated travel minutes.

    No shortcut, reverse-edge substitution, or fabricated travel time is allowed.
    An empty leg is invalid; a one-node leg means the destination has been reached.
    """
    if not remaining or remaining[0] != location:
        raise ValueError('Remaining leg must begin at the actual actor location')
    if len(remaining) == 1:
        return None
    origin, destination = remaining[:2]
    if origin == destination or not network.is_usable(origin, destination):
        raise ValueError(f'Next directed road is not usable: {origin} -> {destination}')
    minutes = network.route_travel_time([origin, destination])
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not isfinite(minutes) or minutes <= 0:
        raise ValueError('Invalid travel time for road segment')
    return origin, destination, float(minutes)
