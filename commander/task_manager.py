from uuid import UUID

from common.enums import TaskStatus, TaskType
from common.models import Task


class TaskManager:
    """
    Manages tasks and enforces valid lifecycle transitions.
    """

    ALLOWED_TRANSITIONS = {
        TaskStatus.PENDING: {
            TaskStatus.NEGOTIATING,
            TaskStatus.BLOCKED,
            TaskStatus.CANCELLED,
        },

        TaskStatus.NEGOTIATING: {
            TaskStatus.ASSIGNED,
            TaskStatus.BLOCKED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        },

        TaskStatus.ASSIGNED: {
            TaskStatus.CONFIRMED,
            TaskStatus.REPLANNING,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        },

        TaskStatus.CONFIRMED: {
            TaskStatus.IN_PROGRESS,
            TaskStatus.REPLANNING,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        },

        TaskStatus.IN_PROGRESS: {
            TaskStatus.COMPLETED,
            TaskStatus.REPLANNING,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        },

        TaskStatus.BLOCKED: {
            TaskStatus.NEGOTIATING,
            TaskStatus.REPLANNING,
            TaskStatus.CANCELLED,
        },

        TaskStatus.FAILED: {
            TaskStatus.REPLANNING,
            TaskStatus.CANCELLED,
        },

        TaskStatus.REPLANNING: {
            TaskStatus.NEGOTIATING,
            TaskStatus.BLOCKED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        },

        TaskStatus.COMPLETED: set(),
        TaskStatus.CANCELLED: set(),
    }

    def __init__(self) -> None:

        self._tasks: dict[UUID, Task] = {}

    # Task creation

    def create_task(
        self,
        case_id: str,
        task_type: TaskType,
        patient_id: str | None = None,
    ) -> Task:

        task = Task(
            case_id=case_id,
            patient_id=patient_id,
            task_type=task_type,
        )

        self._tasks[task.task_id] = (
            task.model_copy(deep=True)
        )

        return task.model_copy(deep=True)

    # Task retrieval

    def get_task(self, task_id: UUID) -> Task:

        if task_id not in self._tasks:
            raise KeyError(f"Unknown task: {task_id}")

        return self._tasks[task_id].model_copy(deep=True)

    def list_tasks(
        self,
        case_id: str | None = None,
        patient_id: str | None = None,
        status: TaskStatus | None = None,
        task_type: TaskType | None = None,
    ) -> list[Task]:

        return [
            task.model_copy(deep=True)
            for task in self._tasks.values()
            if (
                case_id is None
                or task.case_id == case_id
            )
            and (
                patient_id is None
                or task.patient_id == patient_id
            )
            and (
                status is None
                or task.status == status
            )
            and (
                task_type is None
                or task.task_type == task_type
            )
        ]

    # Lifecycle validation

    def can_transition(
        self,
        task_id: UUID,
        new_status: TaskStatus,
    ) -> bool:

        task = self.get_task(task_id)

        new_status = TaskStatus(new_status)

        return new_status in self.ALLOWED_TRANSITIONS[
            task.status
        ]

    def transition(
        self,
        task_id: UUID,
        new_status: TaskStatus,
        *,
        agent_id: str | None = None,
    ) -> Task:

        task = self.get_task(task_id)

        new_status = TaskStatus(new_status)

        if new_status not in self.ALLOWED_TRANSITIONS[
            task.status
        ]:
            raise ValueError(
                f"Invalid task transition: "
                f"{task.status.value} -> {new_status.value}"
            )

        # Assignment requires an agent.

        if new_status == TaskStatus.ASSIGNED:

            if agent_id is None or not agent_id.strip():
                raise ValueError(
                    "Assignment requires a valid agent ID"
                )

            task.assigned_agent_id = agent_id.strip()

        elif agent_id is not None:
            raise ValueError(
                "Agent ID can only be provided during assignment"
            )

        # Execution requires an existing assignment.

        if new_status in {
            TaskStatus.CONFIRMED,
            TaskStatus.IN_PROGRESS,
            TaskStatus.COMPLETED,
        }:

            if task.assigned_agent_id is None:
                raise ValueError(
                    "Task has no assigned agent"
                )

        # Clear invalidated assignments before renegotiation.

        if new_status in {
            TaskStatus.REPLANNING,
            TaskStatus.NEGOTIATING,
        }:
            task.assigned_agent_id = None

        task.status = new_status

        self._tasks[task_id] = task

        return task.model_copy(deep=True)

    # Convenience methods

    def start_negotiation(self, task_id: UUID) -> Task:

        return self.transition(
            task_id,
            TaskStatus.NEGOTIATING,
        )

    def assign_task(
        self,
        task_id: UUID,
        agent_id: str,
    ) -> Task:

        return self.transition(
            task_id,
            TaskStatus.ASSIGNED,
            agent_id=agent_id,
        )

    def confirm_task(self, task_id: UUID) -> Task:

        return self.transition(
            task_id,
            TaskStatus.CONFIRMED,
        )

    def start_task(self, task_id: UUID) -> Task:

        return self.transition(
            task_id,
            TaskStatus.IN_PROGRESS,
        )

    def complete_task(self, task_id: UUID) -> Task:

        return self.transition(
            task_id,
            TaskStatus.COMPLETED,
        )

    def fail_task(self, task_id: UUID) -> Task:

        return self.transition(
            task_id,
            TaskStatus.FAILED,
        )

    def block_task(self, task_id: UUID) -> Task:

        return self.transition(
            task_id,
            TaskStatus.BLOCKED,
        )

    def cancel_task(self, task_id: UUID) -> Task:

        return self.transition(
            task_id,
            TaskStatus.CANCELLED,
        )

    def replan_task(self, task_id: UUID) -> Task:

        return self.transition(
            task_id,
            TaskStatus.REPLANNING,
        )

    # API and dashboard representation

    def snapshot(self) -> list[dict]:

        return [
            task.model_dump(mode="json")
            for task in self._tasks.values()
        ]

    def __len__(self) -> int:

        return len(self._tasks)
