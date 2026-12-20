# Parallel City — metropolitan response

Run `Start_City_Parallel.bat` from the project directory after the tests pass. Open http://127.0.0.1:8012. Original City and Expanded City remain unchanged. Stop the server with Ctrl+C. Select 4–6 patients for the first demo.

## Operation

- Slow/Normal/Fast changes the remaining wall-clock delay and motion progress immediately, without restarting the scenario. In-flight API requests are not accelerated; travel weights are unchanged. Pause prevents the next round; a committed edge's animation finishes first.
- Four real, separately registered ambulances have unique stations, and six rescue-agent instances supply extraction and support. The expanded map has 17 nodes, 34 two-way roads (68 directed edges), eight zones, five hospitals and 24 beds. Select 1–12 patients.
- Each logical round advances at most one eligible action per patient, including one validated directed edge per moving vehicle. Multiple vehicles' recorded movement edges are animated together. This is interleaved multi-patient scheduling, not a continuous-time traffic simulator or multiple unsynchronized Python threads. Extraction and approach can overlap; loading requires confirmed extraction readiness. The API lock and Commander decision lock serialize reservations. Other patients continue when one lacks a feasible resource; invalid assignments are recovered separately. A shared hazard may stop unsafe actions until mitigation is complete.
- The Commander ranks feasible response candidates by patient-to-hospital travel time first; the original utility-based total response ETA rank breaks ties. It still checks triage, capacity, safe access, reservations, roads and agent availability. A reservation consumes capacity before departure. The next fastest *eligible* hospital is selected when the closest cannot take the patient. The hospital comparison panel shows current conditions from the patient's recorded pickup location, not a historical decision log or an automatic reassignment recommendation. No preemption of a valid existing reservation is performed just because a faster hospital becomes available.
- Select a patient in the disruption panel or click an active fleet card before injecting a disruption. A hospital capacity loss can affect several reserved missions; each is reassessed. A road closure is directed. The original recovery logic is used for custody handoffs; support dispatch is tracked in the scheduler. The mode retains finite resources and does not invent a route, repair an injected failure or guarantee recovery if no safe alternative exists. External mutual aid and real-world continuous-time medical dispatch are not implemented.

## Discussion

"We dispatch up to four independent ambulances for different patients. The scheduler interleaves their operations, while the Commander uses validated proposals and commitment acknowledgments to prevent double booking. Hospital selection is based on the minimum feasible weighted travel time with triage and live capacity constraints. As soon as one hospital is saturated, subsequent negotiations exclude its unavailable beds and consider the next suitable hospital. The map renders the actual verified movement records of all ambulances in a round. Playback speed changes wall-clock visualization only."

## Verification

```powershell
python -m pytest tests/test_parallel_policy.py tests/test_parallel_city.py -v --tb=short
python -m pytest -q
```

Optional if Node is installed: `node tests/test_live_playback.cjs`. The package was syntax-checked; policy/topology and timing helpers passed local tests. Browser checks used representative API responses. The nine integration tests require your full repository and virtual environment. Do not treat this mode as verified until those tests pass.
