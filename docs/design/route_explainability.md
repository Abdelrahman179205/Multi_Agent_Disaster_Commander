# Route explainability — presentation guide

## Demonstration
1. Start City with `Start_City.bat`, choose one patient and Slow playback.
2. Start the incident and pause after a plan is confirmed (before extraction or transport).
3. Point to the minute labels on the roads. Blue is the remaining pickup route; green is the remaining transport route. Red arrows identify blocked directed segments.
4. Scroll to **Why this route?** under the map. Both unfinished legs are compared against distinct open alternatives. The numbers are simulated travel minutes from the current network, not geometric map distance.
5. Resume, or block the next road during a recoverable stage. Pause when the new route appears. Show the revised route, changed travel time and revision number. Let the patient reach hospital while the blocked direction remains blocked, if a feasible alternative exists.

## Suggested explanation
“Our environment is a directed weighted graph: locations are vertices, and road segments are edges weighted by simulated travel time. The road agent uses Dijkstra's algorithm to find a minimum-travel-time path over open roads. Under the default conditions, Zone A to HOSP-02 directly costs nine minutes, whereas Zone A to Zone C to HOSP-02 costs five plus three, or eight minutes. The extra junction is therefore worthwhile. The Commander selects a feasible response bundle based on rescue readiness, ambulance availability, hospital suitability and bed reservations as well as route feasibility and estimated response time. If a road closes, the network excludes that directed edge and the agents reconcile a replacement route. The visualization displays the current assigned route and compares it against open alternatives. It does not make or override the dispatch decision.”

## Scope and checks
The comparison is a read-only calculation on the current snapshot for the same leg origin and destination. It is not a record of which alternatives were proposed historically; it does not compare different hospitals or the total response bundle. Completed legs are omitted. When no path exists, it says so; it does not guarantee delivery with exhausted resources. The map is schematic, playback is separate from simulated minutes, and the underlying scheduler is not modified by this upgrade.

Optional JavaScript tests (if Node.js is installed): `node tests/test_route_explanation.js`. Existing Python acceptance tests still apply. The interface was rendered and checked with representative API responses; real-agent operation must be verified in the local repository.
