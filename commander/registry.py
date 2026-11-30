from common.base_agent import BaseAgent
from common.enums import AgentType, AgentStatus


class AgentRegistry:
    """
    Maintains the operational agents known to the Commander.
    """

    def __init__(self) -> None:
        self._agents: dict[str, BaseAgent] = {}

    def register(self, agent: BaseAgent) -> None:
        """
        Register a new operational agent.
        """

        if not isinstance(agent, BaseAgent):
            raise TypeError(
                "Registered agents must inherit BaseAgent"
            )

        if agent.agent_type == AgentType.COMMANDER:
            raise ValueError(
                "Commander cannot register as an operational agent"
            )

        if agent.agent_id in self._agents:
            raise ValueError(
                f"Agent already registered: {agent.agent_id}"
            )

        self._agents[agent.agent_id] = agent

    def unregister(self, agent_id: str) -> BaseAgent:
        """
        Remove an agent from the registry.
        """

        if agent_id not in self._agents:
            raise KeyError(
                f"Unknown agent: {agent_id}"
            )

        return self._agents.pop(agent_id)

    def get(self, agent_id: str) -> BaseAgent:
        """
        Retrieve an agent by its unique identifier.
        """

        if agent_id not in self._agents:
            raise KeyError(
                f"Unknown agent: {agent_id}"
            )

        return self._agents[agent_id]

    def exists(self, agent_id: str) -> bool:
        return agent_id in self._agents

    def list_agents(
        self,
        agent_type: AgentType | None = None,
        status: AgentStatus | None = None,
    ) -> list[BaseAgent]:

        agents = list(self._agents.values())

        if agent_type is not None:
            agents = [
                agent
                for agent in agents
                if agent.agent_type == agent_type
            ]

        if status is not None:
            agents = [
                agent
                for agent in agents
                if agent.status == status
            ]

        return agents

    def available_agents(
        self,
        agent_type: AgentType,
    ) -> list[BaseAgent]:

        return self.list_agents(
            agent_type=agent_type,
            status=AgentStatus.AVAILABLE,
        )

    def update_status(
        self,
        agent_id: str,
        status: AgentStatus,
    ) -> None:

        agent = self.get(agent_id)
        agent.status = AgentStatus(status)

    def snapshot(self) -> list[dict[str, str]]:
        """
        Return serializable agent information for the
        Commander, Integration API, and dashboard.
        """

        return [
            {
                "agent_id": agent.agent_id,
                "agent_type": agent.agent_type.value,
                "status": agent.status.value,
            }
            for agent in self._agents.values()
        ]

    def __len__(self) -> int:
        return len(self._agents)
