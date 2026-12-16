from pydantic import BaseModel, ConfigDict, Field
from typing import Literal, Optional, List
from uuid import UUID
from datetime import datetime

# Single source of truth — the schema previously duplicated this enum and
# silently drifted when new members were added. NETWORK_NODE was removed from
# the Python enum in Cycle 2 (revision c2d_graph_removal); the PG enum VALUE
# stays forever (Postgres cannot DROP a label) but no schema/model code
# references it anymore.
from database_utils.models.crm import TaskJobKind, TaskLinkedObjectType

# ts1_task_status: mirrors TASK_STATUSES / ck_task_status. A Literal so an
# unknown value 422s at the API instead of reaching the CHECK.
# tt1_task_types: CANCELLED is closed like DONE (office cancel, never reopened).
TaskStatus = Literal["PENDING", "ASSIGNED", "IN_PROGRESS", "DONE", "CANCELLED"]

# tt1: a task type subtypes one of the fixed job kinds. PLAN_CHANGE is only
# ever set by the plan-change order builders (doc 85), so a type may not use it.
TaskTypeJobKind = Literal[tuple(k.value for k in TaskJobKind if k is not TaskJobKind.PLAN_CHANGE)]  # type: ignore[valid-type]


class TaskTypeLite(BaseModel):
    id: UUID
    key: str
    name: str

    model_config = ConfigDict(from_attributes=True)


class TaskTypeIn(BaseModel):
    key: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    name: str = Field(min_length=1, max_length=80)
    job_kind: TaskTypeJobKind
    requires_reason: bool = False
    active: bool = True
    position: int = 0


class TaskTypePatch(BaseModel):
    # key and job_kind are immutable: tasks already point at the type.
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    requires_reason: Optional[bool] = None
    active: Optional[bool] = None
    position: Optional[int] = None


class TaskTypeOut(BaseModel):
    id: UUID
    key: str
    name: str
    job_kind: str
    requires_reason: bool
    active: bool
    position: int

    model_config = ConfigDict(from_attributes=True)


class TaskAssigneeSimple(BaseModel):
    id: UUID
    name: str
    email: str

    model_config = ConfigDict(from_attributes=True)


class TaskBase(BaseModel):
    name: str
    description: Optional[str] = None
    due_date: Optional[datetime] = None
    linked_object_type: Optional[TaskLinkedObjectType] = None
    linked_object_id: Optional[UUID] = None


class TaskCreate(TaskBase):
    # Omitted or PENDING/ASSIGNED: derived from the technician assignment.
    status: Optional[TaskStatus] = None
    assignee_ids: Optional[List[UUID]] = []
    position: Optional[int] = None
    time_spent_minutes: Optional[int] = None


class TaskUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    due_date: Optional[datetime] = None
    status: Optional[TaskStatus] = None
    assignee_ids: Optional[List[UUID]] = None
    position: Optional[int] = None
    linked_object_type: Optional[TaskLinkedObjectType] = None
    linked_object_id: Optional[UUID] = None
    time_spent_minutes: Optional[int] = None


class TaskOut(TaskBase):
    id: UUID
    company_id: UUID
    status: TaskStatus = "PENDING"
    position: int
    created_by: Optional[UUID] = None
    created_at: datetime
    updated_at: datetime
    assignees: List[TaskAssigneeSimple] = []
    creator: Optional[TaskAssigneeSimple] = None
    time_spent_minutes: Optional[int] = None
    # Written only by the dispatch ETL; read-only for every other client.
    route_sequence: Optional[int] = None
    # tl1_task_location: the task's own point only (doc 46 §4.2.2); the
    # derived reference point is computed by backend-erp. Inputs live on the
    # backend's TaskCreateIn/TaskUpdateIn.
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    # oa1 (doc 45): the server picked inventory_item_id. Output only.
    onu_auto_assigned: bool = False
    # nm1 (doc 71 §4.1, §4.5). Output only: office_action is set by the
    # backend builders, completed_by / completion_note on close (the note is
    # written through the backend's TaskUpdateIn); completed_by_name is filled
    # by the backend.
    office_action: Optional[str] = None
    provisioning_run_id: Optional[UUID] = None
    completed_by: Optional[UUID] = None
    completed_by_name: Optional[str] = None
    completion_note: Optional[str] = None
    # tt1: tenant subtype (joinedload on list endpoints) and the reason the
    # type or a cancel recorded. Extra fields default None: older consumers
    # keep parsing.
    task_type: Optional[TaskTypeLite] = None
    reason: Optional[str] = None
    # tt1 (doc 85): plan-change orders. The two names are filled by the backend.
    target_service_plan_id: Optional[UUID] = None
    target_plan_name: Optional[str] = None
    current_plan_name: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class TaskMove(BaseModel):
    status: TaskStatus
    position: Optional[int] = None


class TaskBulkReorder(BaseModel):
    status: TaskStatus
    ordered_task_ids: List[UUID]
