# Step review and map decluttering

Parallel City only, after Hospital Dispatch Guard v3. No Python, agent, hospital, or routing changes.

Step Back pauses the browser playback, cancels an active movement animation and renders the previous recorded server snapshot. Each step is an API action, so a concurrent advance_round can contain multiple movements. A request already in progress must finish before review is available. The display includes the historical hospital counts, patient lifecycle, routes, and events. All server-changing controls are disabled while reviewing. Step Forward moves through the recorded snapshots; Return to live jumps to the last snapshot and stays paused. Resume simulation continues from that state, not from the reviewed past. History is kept for up to 200 snapshots in this browser page, including the initial state; reload or Restart clears history. Run one controlling browser tab. This is read-only replay, not backend rollback or branching. Rescue/support team markers and their orange route overlays are hidden; the agents still execute and their data remains in the text and diagnostics.

Verification: `node --test tests/test_simulation_history.cjs` (Node optional); browser test with representative API responses checks hospital closure, review/forward/live, disabled mutations, no extra POSTs, rewind during animation, reset and hidden rescue markers.
