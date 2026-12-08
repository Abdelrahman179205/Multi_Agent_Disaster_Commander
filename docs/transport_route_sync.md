# Transport route reconciliation (post-pickup)

This implements the local simulation portion of Member 3 change request CR-B.
It does not add network message actions or modify any submitted agent implementation.

After loading a patient or advancing a vehicle, flush Member 3, then call:

```python
from simulation.route_sync import sync_transport_route

await member3.flush()
record = await sync_transport_route(commander, plan.plan_id)
```

Repeat after a local reroute and after arrival. The adapter checks the accepted
commitments, matching local ledgers, patient custody, mission identity,
road/ambulance agreement, local route revision history and current road network.
The Commander stores a separate immutable record for the route in force and
uses only its remaining segments when evaluating confirmed plan road health.
The original proposal, plan identifiers, estimated initial ETA and commitments
are unchanged. The latest records are available in `environment.transport_routes`
in `/snapshot`, and directly in `/environment`. Trace event `route_reconciled`
records each accepted revision or progress change. Exact repeated syncs do not
create additional trace events.

The first road closure may still return `manual_required` before reconciliation;
a later successful sync clears the stale road-health reason, not unrelated safety
or capacity problems. No replacement route means no sync; custody remains held.
This is explicit trusted in-process reconciliation, not an authenticated or
automatic distributed protocol. Call only after flush and outside agent exchanges.
Remaining ETA is simulated minutes, not actual response performance.
Records are in memory and retained for audit after completion. No automatic
retry of blocked patients, mid-transport destination changes or new rescue reports
are implemented here. Those require separate decisions and tests.
