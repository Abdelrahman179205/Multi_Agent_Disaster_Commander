"""Explicit mock-only demonstration server; not the operational agent registry."""
from api.main import create_app
from common.enums import AgentType


def create_demo_app():
    from tests.test_communication_integration import make_environment, IntegratedMockAgent
    commander, _, _ = make_environment()
    commander.register_agent(IntegratedMockAgent("MIT-01", AgentType.INCIDENT_MITIGATION))
    return create_app(commander)
