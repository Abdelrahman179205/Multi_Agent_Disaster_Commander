# Adaptive mission recovery

The City API and Command Center API now instantiate `AdaptiveCommandCenter`.
The original `CommandCenter` remains the manually controlled reference for older tests.
This is an in-memory academic simulation with finite resources, not real emergency dispatch.

- Road closures use the existing road agent and verified route-in-force reconciliation.
- Resource failure before loading is recovered through acknowledged release and new negotiation. If an extraction is active and its assignment must be replaced, the team withdraws first; planned withdrawals are distinguished from injected team failures.
- Actual rescue teams RES-01/02/03 provide finite alternatives. The latter two are explicitly configured reserve teams. Failure is not automatically erased.
- Gas leaks trigger withdrawal as needed, then actual mitigation start/completion and clearance before replanning. No manual hazard-clearance click is required when the modeled mitigation can succeed.
- After loading, a broken ambulance or invalid destination invokes supervised holding custody. The runtime checks reachable support, a prospective replacement vehicle and suitable hospital capacity. The support team becomes busy and records its route and travel ETA; the simulation models its arrival and transfer within one discrete action. The patient remains in the source ambulance until that action commits support custody. The previous bundle is released only after transfer; an extracted patient is re-negotiated at the transfer location without repeating extraction. The holding team is freed only when the new ambulance confirms loading. This is a simulated support transfer, not a clinical protocol or continuously timed arrival model.
- When no viable replacement exists, a specific blocked reason is returned and the current custody is preserved. A failed resource or closure is not silently restored, and no hospital capacity is invented. If all resources are exhausted, further external capacity or a recovery event is required. Simulated patient execution is still sequential.
- Recovery attempts stop on unchanged infeasible conditions instead of spinning. Changes to physical conditions permit a retry. The API remains serialized and local-only.

Run `python -m pytest tests/test_adaptive_missions.py -v -s` before demonstration. The test suite requires delivery after each recoverable disruption and verifies that the original failed resource/closed road/full hospital remains unavailable.
