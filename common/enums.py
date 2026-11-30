from enum import StrEnum


class AgentType(StrEnum):
    COMMANDER = "commander"
    INCIDENT_MITIGATION = "incident_mitigation"
    RESCUE = "rescue"
    EMERGENCY_VEHICLE = "emergency_vehicle"
    ROAD_TRAFFIC = "road_traffic"
    HOSPITAL = "hospital"


class MessageType(StrEnum):
    INFORM = "inform"
    REQUEST_FOR_PROPOSALS = "request_for_proposals"
    PROPOSE = "propose"
    ACCEPT = "accept"
    REFUSE = "refuse"
    FAILURE = "failure"
    STATUS_UPDATE = "status_update"


class AgentStatus(StrEnum):
    AVAILABLE = "available"
    BUSY = "busy"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


class TaskType(StrEnum):
    INCIDENT_ASSESSMENT = "incident_assessment"
    HAZARD_MITIGATION = "hazard_mitigation"
    PATIENT_EXTRACTION = "patient_extraction"
    ROUTE_PLANNING = "route_planning"
    PATIENT_TRANSPORT = "patient_transport"
    HOSPITAL_RESERVATION = "hospital_reservation"
    PATIENT_HANDOVER = "patient_handover"


class TaskStatus(StrEnum):
    PENDING = "pending"
    NEGOTIATING = "negotiating"
    ASSIGNED = "assigned"
    CONFIRMED = "confirmed"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    BLOCKED = "blocked"
    FAILED = "failed"
    CANCELLED = "cancelled"
    REPLANNING = "replanning"


class HazardStatus(StrEnum):
    UNSAFE = "unsafe"
    MITIGATING = "mitigating"
    SAFE = "safe"


class PatientPriority(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
