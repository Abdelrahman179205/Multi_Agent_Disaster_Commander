"""Pure directed-edge contract tests; no mocked agent-success claims."""
import pytest
from simulation.verified_travel import next_edge


class Roads:
    def __init__(self):
        self.edges = {('A', 'B'): 4, ('B', 'C'): 3, ('A', 'C'): 9}
        self.closed = set()

    def is_usable(self, a, b):
        return (a, b) in self.edges and (a, b) not in self.closed

    def route_travel_time(self, route):
        return sum(self.edges[e] for e in zip(route, route[1:]))


def test_exact_next_edge_not_direct_shortcut():
    n = Roads()
    assert next_edge(n, 'A', ['A', 'B', 'C']) == ('A', 'B', 4)
    assert next_edge(n, 'B', ['B', 'C']) == ('B', 'C', 3)
    assert next_edge(n, 'C', ['C']) is None


@pytest.mark.parametrize('location,leg', [('A', []), ('B', ['A','B']), ('C', ['C','A']), ('A',['A','A'])])
def test_invalid_or_reversed_edge_rejected(location,leg):
    with pytest.raises(ValueError):
        next_edge(Roads(),location,leg)


def test_closed_edge_cannot_be_crossed_even_when_reverse_or_direct_alternative_exists():
    n = Roads()
    n.edges[('B','A')] = 4
    n.closed.add(('A','B'))
    with pytest.raises(ValueError): next_edge(n,'A',['A','B','C'])
    assert next_edge(n,'A',['A','C']) == ('A','C',9)
    assert next_edge(n,'B',['B','A']) == ('B','A',4)


@pytest.mark.parametrize('minutes', [float('nan'),float('inf'),-1,0,True])
def test_invalid_travel_duration_rejected(minutes):
    n = Roads()
    n.route_travel_time = lambda route: minutes
    with pytest.raises(ValueError): next_edge(n,'A',['A','B'])
