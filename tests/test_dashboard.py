"""Dashboard views of rescue progress and replanning."""
import pytest

from dashboard import view
from tests.test_demo import HAPPY, play


def snapshot_of(demo):
    return {**demo.commander.snapshot(), "environment": demo.commander.decision.updates.snapshot()}


@pytest.mark.asyncio
async def test_views_follow_the_patient_from_report_to_handover():
    demo = await play(*HAPPY)
    snapshot = snapshot_of(demo)
    incident = snapshot["incidents"][0]
    patient = incident["patients"][0]
    assert all(view.stage_flags(incident, patient, snapshot))
    assert view.headline(incident, patient, snapshot)[0] == "success"
    assert view.measures(snapshot)["delivered"] == 1
    assert view.measures(snapshot)["handover_seconds"] is not None
    plan = view.current_plan(snapshot, "CASE-001", "PAT-001")[0]
    commitments = view.plan_commitments(snapshot, plan)
    assert commitments and all(c["conversation_id"] == plan["conversation_id"]
                               for c in commitments)
    (progress,) = view.rescue_progress(snapshot, "CASE-001", "PAT-001")
    assert progress["phase"] == "completed"
    assert any("extraction completed" in r["text"] for r in view.timeline(snapshot))
    assert any(r["conversation_id"] != "—" for r in view.timeline(snapshot))


@pytest.mark.asyncio
async def test_replanning_is_shown_with_cause_and_both_plans():
    demo = await play(*HAPPY[:2], "hospital_full")
    (row,) = view.replans(snapshot_of(demo))
    assert row["success"] and "hospital" in row["cause"]
    assert row["old"]["hospital"]["agent_id"] != row["new"]["hospital"]["agent_id"]
    assert any(r["kind"] == "Replanning" for r in view.timeline(snapshot_of(demo)))


def test_reason_codes_are_translated_and_unknown_text_is_kept():
    assert view.plain_reason("road_closed:A->B; road_closed:B->C") == "a road on the route closed"
    assert view.plain_reason("Something else") == "Something else"


def test_dashboard_page_renders_without_errors_through_the_whole_scenario(monkeypatch):
    """Runs the real Streamlit script against the demo app."""
    import httpx
    from fastapi.testclient import TestClient
    from streamlit.testing.v1 import AppTest

    from api.demo import create_demo_app

    with TestClient(create_demo_app()) as client:
        monkeypatch.setattr(httpx, "request", lambda method, url, timeout: client.request(
            method, url.removeprefix("http://127.0.0.1:8000")))
        monkeypatch.delenv("COMMANDER_API_URL", raising=False)
        page = AppTest.from_file("../dashboard/app.py", default_timeout=60).run()
        for action in HAPPY[:2] + ["hospital_full"] + HAPPY[2:]:
            page.button(key=action).click().run()
            assert not page.exception, (action, page.exception)
        assert any("Task complete" in box.value for box in page.success)
