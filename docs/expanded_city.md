# Expanded City scenario

Run `Start_City_Expanded.bat` from the project root after passing the acceptance tests. The new app uses `http://127.0.0.1:8011`; `Start_City.bat` still runs the original two-hospital, 1–3 patient profile on port 8010. Both are independent in-memory simulations. Select 1–12 patients before starting; reset to choose a different count. Default selection is six.

Expanded City registers five actual HospitalAgent instances with 24 total beds (3, 2, 6, 6, 7), each with a one-bed urgent reserve, two existing ambulance agents, three rescue teams, mitigation and road agents. All five hospitals participate in the existing contract-net negotiations and reserve, revoke and admit actual simulated patients. The 15 nodes are eight zones, five hospitals and two ambulance stations. There are 28 physical road connections, each initially represented by two directed edges. The initial incident is still in Zone A. Road weights are simulated travel minutes, not distance, and the original 12 roads retain their costs. New roads are real backend graph edges; no street shown on the map is merely decorative. Map geometry is schematic. A new Expand map control supports browser fullscreen where available.

The existing sequential scheduler, route revision tracking, rescue and recovery logic remain unchanged; the three shared runtime constructors now accept optional environment configuration, with original defaults. The expanded API validates the same 1–12 patient range as its runtime. No new dependency. This is not concurrent dispatch or a multi-incident scheduler. Resource exhaustion can still require safe waiting. Capacity is deliberately sufficient for 12 nonurgent patients even if one whole hospital is lost; accessibility, vehicle and rescue failures can still make missions infeasible.

## Tests

```powershell
python -m pytest tests/test_metro_layout.py tests/test_expanded_city.py -v --tb=short
python -m pytest -q
```

The first file verifies topology, weights, coordinates and capacity assumptions. The second executes the actual HTTP runtime, checks every edge movement and ensures all 12 patients are admitted, capacities are real, one full hospital stays full while alternatives are used, and a closed road stays closed. It also verifies reset, validation and original-mode compatibility.

## Presentation

Start with six patients and Normal speed. Show the free bed indicators and routing comparison. After confirmation, introduce a hospital closure or road failure and observe the replacement plan or detour. Use Expand map or Present for the discussion. For larger load, choose 12 patients after Restart. The frontend remains on the same trusted localhost process as the API.
