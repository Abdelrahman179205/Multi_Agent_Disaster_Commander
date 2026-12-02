"""Road network model for the Road Traffic Agent (Member 3).

A NetworkX directed, weighted graph. Every edge is one directed road
segment and carries:

* origin / destination  - location identifiers
* travel_time           - simulated minutes (finite, > 0)
* available             - False while the segment cannot be used for an
                          operational reason (damage, debris, congestion)
* closed                - True while the segment is officially closed

A segment is usable only when it is available and not closed. Routing
never uses an unusable segment.

Directed edges match the Commander's representation of closed segments
(contract v0.4: "Road segments are directed edges"). A two-way street is
two segments; closing one direction leaves the other open.
"""

import math
from dataclasses import dataclass

import networkx as nx


class UnknownLocationError(KeyError):
    """Raised when a location is not part of the road network."""


class UnknownRoadError(KeyError):
    """Raised when a directed road segment does not exist."""


Segment = tuple[str, str]


@dataclass(frozen=True)
class RouteResult:
    """Outcome of one shortest-travel-time calculation."""

    origin: str
    destination: str
    nodes: tuple[str, ...]
    eta: float | None
    reason: str | None = None

    @property
    def feasible(self) -> bool:
        return self.eta is not None

    @property
    def segments(self) -> tuple[Segment, ...]:
        return tuple(zip(self.nodes, self.nodes[1:]))


@dataclass(frozen=True)
class TripPlan:
    """Pickup leg plus transport leg for one ambulance-hospital pair."""

    pickup: RouteResult
    transport: RouteResult

    @property
    def feasible(self) -> bool:
        return self.pickup.feasible and self.transport.feasible

    @property
    def total_eta(self) -> float | None:
        if not self.feasible:
            return None
        return self.pickup.eta + self.transport.eta

    @property
    def reason(self) -> str | None:
        reasons = [r.reason for r in (self.pickup, self.transport) if r.reason]
        return "; ".join(reasons) or None


def _identifier(value, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{label} must be a non-empty, trimmed identifier")
    return value


def _travel_time(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Travel time must be a number of simulated minutes")
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Travel time must be finite and greater than zero")
    return value


class RoadNetwork:
    """Directed weighted road graph with availability and closures."""

    def __init__(self) -> None:
        self._graph = nx.DiGraph()

    # ==================================================
    # Construction
    # ==================================================

    def add_location(self, location: str) -> None:
        self._graph.add_node(_identifier(location, "Location"))

    def add_road(
        self,
        origin: str,
        destination: str,
        travel_time: float,
        *,
        two_way: bool = False,
    ) -> None:
        """Add a directed segment (and its reverse when two_way=True)."""
        origin = _identifier(origin, "Origin")
        destination = _identifier(destination, "Destination")
        if origin == destination:
            raise ValueError("Road endpoints must differ")
        minutes = _travel_time(travel_time)

        pairs = [(origin, destination)]
        if two_way:
            pairs.append((destination, origin))
        for a, b in pairs:
            if self._graph.has_edge(a, b):
                raise ValueError(f"Road already exists: {a}->{b}")
        for a, b in pairs:
            self._graph.add_edge(a, b, origin=a, destination=b,
                                 travel_time=minutes, available=True, closed=False)

    # ==================================================
    # Queries
    # ==================================================

    @property
    def graph(self) -> nx.DiGraph:
        """A read-only view of the underlying graph."""
        return self._graph.copy(as_view=True)

    @property
    def locations(self) -> tuple[str, ...]:
        return tuple(self._graph.nodes)

    def has_location(self, location: str) -> bool:
        return isinstance(location, str) and location in self._graph

    def require_location(self, location: str) -> str:
        if not self.has_location(location):
            raise UnknownLocationError(f"Unknown location: {location}")
        return location

    def has_road(self, origin: str, destination: str) -> bool:
        return self._graph.has_edge(origin, destination)

    def road(self, origin: str, destination: str) -> dict:
        if not self._graph.has_edge(origin, destination):
            raise UnknownRoadError(f"Unknown road: {origin}->{destination}")
        return dict(self._graph.edges[origin, destination])

    def roads(self) -> list[dict]:
        return [dict(data) for _, _, data in self._graph.edges(data=True)]

    def is_usable(self, origin: str, destination: str) -> bool:
        if not self._graph.has_edge(origin, destination):
            return False
        data = self._graph.edges[origin, destination]
        return data["available"] and not data["closed"]

    @property
    def closed_segments(self) -> set[Segment]:
        return {(a, b) for a, b, closed in self._graph.edges(data="closed") if closed}

    @property
    def unavailable_segments(self) -> set[Segment]:
        return {(a, b) for a, b, ok in self._graph.edges(data="available") if not ok}

    # ==================================================
    # Road conditions (local state only)
    # ==================================================

    def _edge(self, origin: str, destination: str) -> dict:
        if not self._graph.has_edge(origin, destination):
            raise UnknownRoadError(f"Unknown road: {origin}->{destination}")
        return self._graph.edges[origin, destination]

    def close_road(self, origin: str, destination: str) -> bool:
        """Close one directed segment. Returns True if the state changed."""
        edge = self._edge(origin, destination)
        changed = not edge["closed"]
        edge["closed"] = True
        return changed

    def open_road(self, origin: str, destination: str) -> bool:
        edge = self._edge(origin, destination)
        changed = edge["closed"]
        edge["closed"] = False
        return changed

    def set_available(self, origin: str, destination: str, available: bool) -> bool:
        if not isinstance(available, bool):
            raise ValueError("Availability must be a boolean")
        edge = self._edge(origin, destination)
        changed = edge["available"] != available
        edge["available"] = available
        return changed

    def set_travel_time(self, origin: str, destination: str, travel_time: float) -> None:
        self._edge(origin, destination)["travel_time"] = _travel_time(travel_time)

    # ==================================================
    # Routing
    # ==================================================

    def _usable_view(self) -> nx.DiGraph:
        return nx.subgraph_view(
            self._graph,
            filter_edge=lambda a, b: self.is_usable(a, b),
        )

    def shortest_route(self, origin: str, destination: str) -> RouteResult:
        """Dijkstra shortest travel time over usable segments only."""
        self.require_location(origin)
        self.require_location(destination)

        if origin == destination:
            return RouteResult(origin, destination, (origin,), 0.0)

        try:
            eta, nodes = nx.single_source_dijkstra(
                self._usable_view(), origin, destination, weight="travel_time")
        except nx.NetworkXNoPath:
            return RouteResult(
                origin, destination, (), None,
                reason=f"No open route from {origin} to {destination}")

        return RouteResult(origin, destination, tuple(nodes), float(eta))

    def plan_trip(self, vehicle_location: str, pickup_location: str,
                  hospital_location: str) -> TripPlan:
        """Pickup leg (vehicle -> patient) and transport leg (patient -> hospital)."""
        return TripPlan(
            pickup=self.shortest_route(vehicle_location, pickup_location),
            transport=self.shortest_route(pickup_location, hospital_location),
        )

    def plan_from(self, location: str, pickup_location: str | None,
                  hospital_location: str) -> TripPlan:
        """Remaining trip from the ambulance's current location.

        With pickup_location=None (pickup already done) the pickup leg is
        empty (zero minutes at the current location) and only the transport
        leg location -> hospital is calculated.
        """
        if pickup_location is None:
            return TripPlan(pickup=self.shortest_route(location, location),
                            transport=self.shortest_route(location, hospital_location))
        return self.plan_trip(location, pickup_location, hospital_location)

    def blocked_segments(self, route: list[str] | tuple[str, ...]) -> list[str]:
        """Reasons why an existing route can no longer be driven (empty if usable)."""
        reasons = []
        for location in route:
            if not self.has_location(location):
                reasons.append(f"unknown_location:{location}")
        for a, b in zip(route, route[1:]):
            if not self._graph.has_edge(a, b):
                reasons.append(f"no_road:{a}->{b}")
            elif self._graph.edges[a, b]["closed"]:
                reasons.append(f"road_closed:{a}->{b}")
            elif not self._graph.edges[a, b]["available"]:
                reasons.append(f"road_unavailable:{a}->{b}")
        return reasons

    def route_travel_time(self, route: list[str] | tuple[str, ...]) -> float:
        """Current travel time of an existing route (raises if it is not drivable)."""
        reasons = self.blocked_segments(route)
        if reasons:
            raise ValueError("; ".join(reasons))
        return float(sum(self._graph.edges[a, b]["travel_time"]
                         for a, b in zip(route, route[1:])))

    def snapshot(self) -> dict:
        return {
            "locations": list(self.locations),
            "roads": sorted(self.roads(), key=lambda r: (r["origin"], r["destination"])),
            "closed_segments": [list(s) for s in sorted(self.closed_segments)],
            "unavailable_segments": [list(s) for s in sorted(self.unavailable_segments)],
        }
