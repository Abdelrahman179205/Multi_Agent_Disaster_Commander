# Live hospital authorization — Parallel City v3

A proposed bed count is not a reservation. Every new dispatch must have current
free staffed capacity and satisfy triage; every existing movement/arrival must
have an exact live HELD reservation matching plan, patient, case, conversation,
proposal, commitment and destination. Zero free beds with HELD beds is not a
closure: the reserved patients may still arrive. The hospital-wide disruption
withdraws capacity and revokes every held reservation, without inventing
occupied beds. All affected navigation routes are suspended immediately and
existing recovery logic negotiates replacements. An already recorded admission
may be reconciled but never reused as a travel ticket.

UI shows the same capacity status on the map and resource cards and identifies
each vehicle's authorized destination, or reassignment. Hospital locations are
also road-network junctions; passing a hospital node is not admission there.

Original road topology, agent implementations, legacy APIs and playback clock
are unchanged. This fix does not implement direct in-vehicle hospital reassignment;
existing supervised recovery remains responsible for onboard patients. Run the
real-agent tests to verify recovery continues under actual capacity losses.
