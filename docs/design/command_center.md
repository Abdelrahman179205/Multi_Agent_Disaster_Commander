# Command Center presentation mode

Run `Start_Project.bat` in the project root (existing `.venv` required). Stop
any previous Uvicorn/Streamlit sessions first. The launcher starts both local
servers, waits for health checks, opens the frontend and terminates its own
children when stopped with Ctrl+C. The existing dashboard and APIs are retained.

Start runs one valid stage per playback interval. Pause stops the automatic
client driver; Step once advances a single stage. Select 1–3 patients before
starting. The actual Commander selects plans; actual rescue, hospital, road and
ambulance agents execute their simulated duties. The presentation driver
processes patients sequentially (no independent concurrent event scheduler).

Disruption controls are available only when supported by the current state.
They pause playback before changing the environment. Resume once the system
has a valid next action. If no safe action exists, the driver pauses rather
than silently clearing hazards, releasing custody or retrying indefinitely.
Use recovery controls where available; post-extraction hospital loss may
require manual recovery not implemented in this presentation driver.

The map shows backend network edges, active mission routes and confirmed agent
locations on a schematic layout. Vehicle animations replay verified discrete
location changes along the previous mission route; they are not continuous
physical movement or simulated GPS. Playback speed changes wall-clock display
interval, not estimated travel time. All data is in-memory. Reset discards the
current academic simulation. Single local operator only; no authentication or
real-world emergency dispatch. No new agent message types.

Test: `python -m pytest tests/test_command_center.py -v` then
`python -m pytest -q`. Existing tests and interfaces remain unchanged.
