from uuid import UUID

from common.base_agent import BaseAgent
from common.enums import (
    AgentType,
    AgentStatus,
    HazardStatus,
    TaskType,
    TaskStatus,
)
from common.models import Incident, Patient, Task

from commander.registry import AgentRegistry
from commander.state import OperationalState
from commander.task_manager import TaskManager
from commander.trace import EventTrace, EventType
from commander.router import MessageRouter


class Commander:
    """
    Central coordination component of the
    Multi-Agent Disaster Commander system.
    """

    TASK_AGENT_TYPES = {
        TaskType.INCIDENT_ASSESSMENT:
            AgentType.INCIDENT_MITIGATION,

        TaskType.HAZARD_MITIGATION:
            AgentType.INCIDENT_MITIGATION,

        TaskType.PATIENT_EXTRACTION:
            AgentType.RESCUE,

        TaskType.ROUTE_PLANNING:
            AgentType.ROAD_TRAFFIC,

        TaskType.PATIENT_TRANSPORT:
            AgentType.EMERGENCY_VEHICLE,

        TaskType.HOSPITAL_RESERVATION:
            AgentType.HOSPITAL,

        TaskType.PATIENT_HANDOVER:
            AgentType.HOSPITAL,
    }

    PATIENT_TASKS = {
        TaskType.PATIENT_EXTRACTION,
        TaskType.ROUTE_PLANNING,
        TaskType.PATIENT_TRANSPORT,
        TaskType.HOSPITAL_RESERVATION,
        TaskType.PATIENT_HANDOVER,
    }

    def __init__(
        self,
        agent_id: str = "CMD-01",
    ) -> None:

        if not agent_id.strip():
            raise ValueError(
                "Commander ID cannot be empty"
            )

        self.agent_id = agent_id.strip()
        self.agent_type = AgentType.COMMANDER

        self.registry = AgentRegistry()
        self.state = OperationalState()
        self.tasks = TaskManager()
        self.trace = EventTrace()

        self.router = MessageRouter(
            registry=self.registry,
            trace=self.trace,
            commander_id=self.agent_id,
        )

    # ==================================================
    # Agent management
    # ==================================================

    def register_agent(self, agent: BaseAgent) -> None:

        if agent.agent_id == self.agent_id:
            raise ValueError(
                "Agent ID conflicts with Commander ID"
            )

        self.registry.register(agent)

        self.trace.record(
            EventType.AGENT_REGISTERED,
            f"Registered agent {agent.agent_id}",
            agent_id=agent.agent_id,
            details={
                "agent_type": agent.agent_type.value,
                "status": agent.status.value,
            },
        )

    def update_agent_status(
        self,
        agent_id: str,
        status: AgentStatus,
    ) -> None:

        agent = self.registry.get(agent_id)

        previous_status = agent.status
        status = AgentStatus(status)

        self.registry.update_status(agent_id, status)

        if previous_status == status:
            return

        self.trace.record(
            EventType.AGENT_STATUS_CHANGED,
            f"{agent_id}: {previous_status.value} "
            f"-> {status.value}",
            agent_id=agent_id,
            details={
                "previous_status": previous_status.value,
                "new_status": status.value,
            },
        )

    # ==================================================
    # Incident management
    # ==================================================

    def add_incident(
        self,
        incident: Incident,
    ) -> None:

        self.state.add_incident(incident)

        self.trace.record(
            EventType.INCIDENT_CREATED,
            incident.description,
            case_id=incident.case_id,
            details={
                "incident": incident.model_dump(
                    mode="json"
                )
            },
        )

    def update_hazard(
        self,
        case_id: str,
        hazard_status: HazardStatus,
        safe_zones: list[str],
    ) -> Incident:

        previous = self.state.get_incident(case_id)

        incident = self.state.update_hazard(
            case_id,
            hazard_status,
            safe_zones,
        )

        self.trace.record(
            EventType.HAZARD_UPDATED,
            f"Hazard status: "
            f"{previous.hazard_status.value} -> "
            f"{incident.hazard_status.value}",
            case_id=case_id,
            details={
                "previous_status":
                    previous.hazard_status.value,
                "hazard_status":
                    incident.hazard_status.value,
                "safe_zones":
                    incident.safe_zones,
            },
        )

        return incident

    def is_safe_access(
        self,
        case_id: str,
        location: str,
    ) -> bool:

        return self.state.is_safe_access(
            case_id,
            location,
        )

    # ==================================================
    # Patient state management
    # ==================================================

    def update_patient(
        self,
        case_id: str,
        patient_id: str,
        *,
        extracted: bool | None = None,
        ready_for_transport: bool | None = None,
        delivered: bool | None = None,
    ) -> Patient:

        patient = self.state.update_patient(
            case_id,
            patient_id,
            extracted=extracted,
            ready_for_transport=ready_for_transport,
            delivered=delivered,
        )

        self.trace.record(
            EventType.PATIENT_UPDATED,
            f"Patient {patient_id} state updated",
            case_id=case_id,
            patient_id=patient_id,
            details={
                "patient": patient.model_dump(
                    mode="json"
                )
            },
        )

        return patient

    # ==================================================
    # Task management
    # ==================================================

    def create_task(
        self,
        case_id: str,
        task_type: TaskType,
        patient_id: str | None = None,
    ) -> Task:

        self.state.get_incident(case_id)

        task_type = TaskType(task_type)

        if (
            task_type in self.PATIENT_TASKS
            and patient_id is None
        ):
            raise ValueError(
                "This task requires a patient ID"
            )

        if patient_id is not None:

            self.state.get_patient(
                case_id,
                patient_id,
            )

        task = self.tasks.create_task(
            case_id=case_id,
            task_type=task_type,
            patient_id=patient_id,
        )

        self.trace.record(
            EventType.TASK_CREATED,
            f"Created task: {task.task_type.value}",
            case_id=case_id,
            patient_id=patient_id,
            task_id=str(task.task_id),
            details={
                "task": task.model_dump(mode="json")
            },
        )

        return task

    def transition_task(
        self,
        task_id: UUID,
        new_status: TaskStatus,
        *,
        agent_id: str | None = None,
    ) -> Task:
        """
        Update task bookkeeping and record the change.

        Full execution authorization and resource
        commitments are handled by later coordination
        logic.
        """

        previous = self.tasks.get_task(task_id)
        new_status = TaskStatus(new_status)

        if new_status == TaskStatus.ASSIGNED:

            if agent_id is None:
                raise ValueError(
                    "Assignment requires an agent ID"
                )

            agent = self.registry.get(agent_id)

            expected_type = self.TASK_AGENT_TYPES[
                previous.task_type
            ]

            if agent.agent_type != expected_type:
                raise ValueError(
                    "Agent type is incompatible with task"
                )

            if agent.status != AgentStatus.AVAILABLE:
                raise ValueError(
                    "Assigned agent is not available"
                )

        task = self.tasks.transition(
            task_id,
            new_status,
            agent_id=agent_id,
        )

        self.trace.record(
            EventType.TASK_STATUS_CHANGED,
            f"{previous.status.value} -> "
            f"{task.status.value}",
            case_id=task.case_id,
            patient_id=task.patient_id,
            task_id=str(task.task_id),
            agent_id=(
                task.assigned_agent_id
                or previous.assigned_agent_id
            ),
            details={
                "previous_status":
                    previous.status.value,
                "new_status":
                    task.status.value,
                "assigned_agent_id":
                    task.assigned_agent_id,
                "previous_agent_id":
                    previous.assigned_agent_id,
            },
        )

        return task

    # ==================================================
    # Unified system snapshot
    # ==================================================

    def snapshot(self) -> dict:

        return {
            "commander": {
                "agent_id": self.agent_id,
                "agent_type": self.agent_type.value,
            },
            "agents": self.registry.snapshot(),
            **self.state.snapshot(),
            "tasks": self.tasks.snapshot(),
            "events": self.trace.snapshot(),
            "latest_sequence":
                self.trace.latest_sequence,
        }
