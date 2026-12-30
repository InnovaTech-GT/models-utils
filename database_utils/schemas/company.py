# schemas/company.py
from pydantic import BaseModel, EmailStr, field_validator, model_validator, ConfigDict, Field, ValidationError
from typing import Literal, Optional
from datetime import datetime
from uuid import UUID
from database_utils.models.isp import CANONICAL_PLAYBOOK_PURPOSES, PLAYBOOK_PURPOSE_PATTERN
from database_utils.utils.timezone_utils import now_gt, make_aware_gt


class BankAccount(BaseModel):
    """mi2: the account collectors deposit cash into (cobros "Efectivo en
    mano" bank card)."""
    model_config = ConfigDict(extra="forbid")

    holder: str = Field(..., min_length=1, max_length=120)
    bank: str = Field(..., min_length=1, max_length=80)
    account: str = Field(..., min_length=1, max_length=40)
    # Display strings, shown as typed ("Monetaria", "GTQ").
    type: str = Field(..., min_length=1, max_length=40)
    currency: str = Field("GTQ", min_length=1, max_length=8)


# Mon=0 .. Sun=6 (datetime.weekday()); the default when working_days is absent.
DEFAULT_WORKING_DAYS = [0, 1, 2, 3, 4, 5]


class TechnicianTool(BaseModel):
    """doc 89: a custom playbook purpose the technicians app may run."""
    model_config = ConfigDict(extra="forbid")

    purpose: str = Field(pattern=PLAYBOOK_PURPOSE_PATTERN)
    label: Optional[str] = Field(None, max_length=60)
    # Ask before running; off only for a tool that just reads.
    confirm: bool = True

    @field_validator("purpose")
    @classmethod
    def _custom_only(cls, v):
        if v in CANONICAL_PLAYBOOK_PURPOSES:
            raise ValueError(f"{v} changes the service status or billing: it cannot be a technician tool")
        return v


class MobileSettings(BaseModel):
    """mi2: company.mobile_settings (JSON). Strict — unknown keys are
    rejected so a typo cannot silently persist."""
    model_config = ConfigDict(extra="forbid")

    bank_account: Optional[BankAccount] = None
    collector_daily_goal: Optional[int] = Field(None, ge=0)
    technician_daily_goal: Optional[int] = Field(None, ge=0)
    # cp1: days field staff work (Mon=0). None = DEFAULT_WORKING_DAYS.
    working_days: Optional[list[int]] = None
    # doc 89: custom purposes offered in the app (DIAGNOSTIC* ones always are).
    technician_tools: Optional[list[TechnicianTool]] = Field(None, max_length=20)

    @field_validator("technician_tools")
    @classmethod
    def _unique_tools(cls, v):
        if v and len({t.purpose for t in v}) != len(v):
            raise ValueError("technician_tools must not repeat a purpose")
        return v

    @field_validator("working_days")
    @classmethod
    def _check_working_days(cls, v):
        if v is None:
            return v
        if not v or len(set(v)) != len(v) or any(d < 0 or d > 6 for d in v):
            raise ValueError("working_days must be a non-empty list of unique ints 0..6")
        return sorted(v)


class PortalContact(BaseModel):
    """cp1: contact block the captive portal shows."""
    model_config = ConfigDict(extra="forbid")

    whatsapp: Optional[str] = Field(None, max_length=40)
    phone: Optional[str] = Field(None, max_length=40)
    hours: Optional[str] = Field(None, max_length=120)
    message: Optional[str] = Field(None, max_length=500)


class DunningSettings(BaseModel):
    """cp1 (doc 52 §2.1): company.dunning_settings (JSON). Strict like
    MobileSettings. NULL column = everything off."""
    model_config = ConfigDict(extra="forbid")

    auto_suspension_mode: Literal["OFF", "REPORT", "ON"] = "OFF"
    min_overdue_orders: int = Field(2, ge=1)
    captive_portal_enabled: bool = False
    portal_contact: PortalContact = Field(default_factory=PortalContact)
    # Calendar days from the suspension date (D7).
    promise_window_days: int = Field(3, ge=0)
    # 0 = promises off.
    promise_capacity_pct: int = Field(20, ge=0, le=100)
    promise_reconnect_enabled: bool = False

    @model_validator(mode="after")
    def _reconnect_needs_cron(self):
        # Without ON nobody re-suspends after a broken promise (doc 52 §4.4).
        if self.promise_reconnect_enabled and self.auto_suspension_mode != "ON":
            raise ValueError("promise_reconnect_enabled requires auto_suspension_mode 'ON'")
        return self


class TrafficSettings(BaseModel):
    """sm1: company.traffic_settings (JSON). NULL column = these defaults
    (models.traffic.TRAFFIC_SETTINGS_DEFAULTS). A service is saturated on a
    day when its 5-minute averages stayed over saturation_pct of the plan
    speed for at least saturation_minutes_per_day minutes."""
    model_config = ConfigDict(extra="forbid")

    saturation_pct: int = Field(90, ge=50, le=100)
    saturation_minutes_per_day: int = Field(30, ge=5, le=1440)
    retention_5m_days: int = Field(7, ge=1, le=31)
    retention_1h_days: int = Field(90, ge=7, le=400)
    retention_1d_days: int = Field(730, ge=30, le=3650)
    # tm1 (doc 74): what the poller reads on the tenant's routers, and how a
    # counter name links to a service. The template is the playbook language
    # over client.* / service.* / service_plan.* (utils/traffic_match.py),
    # rendered per service and compared exactly with the counter name.
    # None = nothing is stored.
    source: Literal["mikrotik_queue", "interface"] = "mikrotik_queue"
    match_template: Optional[str] = Field(None, max_length=200)

    @field_validator("match_template")
    @classmethod
    def _match_template(cls, v):
        if v is None or not v.strip():
            return None
        from database_utils.utils.traffic_match import check_match_template
        v = v.strip()
        check_match_template(v)
        return v

    @model_validator(mode="after")
    def _rollups_outlive_detail(self):
        if not (self.retention_5m_days <= self.retention_1h_days <= self.retention_1d_days):
            raise ValueError("retention must grow from 5m to 1h to 1d")
        return self


def merge_settings(stored: Optional[dict], patch: Optional[BaseModel], model: type[BaseModel]) -> dict:
    """Deep-merge a partial settings patch over the stored JSON and re-validate.

    The JSON columns (`mobile_settings`, `dunning_settings`, `traffic_settings`) are written by
    several pages that each send a subset of keys; replacing the column would
    reset the others to their defaults (e.g. auto_suspension_mode -> OFF).
    Only keys the client set (`exclude_unset`) are applied, so model-level
    rules (reconnect needs mode ON) are checked on the merged result.
    """
    def deep(base: dict, over: dict) -> dict:
        out = dict(base)
        for k, v in over.items():
            out[k] = deep(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
        return out

    over = patch.model_dump(exclude_unset=True) if patch is not None else {}
    return model.model_validate(deep(stored or {}, over)).model_dump(mode="json")


class CompanyBase(BaseModel):
    name: str
    email: Optional[EmailStr] = None
    phone: Optional[str] = None
    active: Optional[bool] = True
    start_date: Optional[datetime] = None
    tier_id: Optional[UUID] = None
    tax_id: Optional[str] = None
    address: Optional[str] = ''

    @field_validator('start_date', mode='before')
    @classmethod
    def set_default_start_date(cls, v):
        """Set default start_date to current Guatemala time if not provided."""
        if v is None:
            return now_gt()
        # If provided, ensure it's timezone-aware
        if isinstance(v, datetime):
            return make_aware_gt(v)
        return v


class CompanyCreate(CompanyBase):
    pass


class CompanyUpdate(BaseModel):
    """Used for PATCH - all fields optional"""
    name: Optional[str] = None
    email: Optional[EmailStr] = None
    phone: Optional[str] = None
    active: Optional[bool] = None
    start_date: Optional[datetime] = None
    tier_id: Optional[UUID] = None
    tax_id: Optional[str] = None
    address: Optional[str] = None
    mobile_settings: Optional[MobileSettings] = None
    dunning_settings: Optional[DunningSettings] = None
    traffic_settings: Optional[TrafficSettings] = None


class CompanyOut(CompanyBase):
    id: UUID
    mobile_settings: Optional[MobileSettings] = None
    dunning_settings: Optional[DunningSettings] = None
    traffic_settings: Optional[TrafficSettings] = None

    model_config = ConfigDict(from_attributes=True)


# --- mpb1 (doc 70 §7.1): playbook self-management ---------------------------

PlaybookManagementStatus = Literal["PENDING", "APPROVED", "DENIED", "CANCELLED", "REVOKED"]


class PlaybookManagement(BaseModel):
    """company.playbook_management: the self-management request and its
    decision. Written only by auth-erp services/playbook_management.transition;
    never part of CompanyUpdate (a tenant could otherwise approve itself)."""
    model_config = ConfigDict(extra="forbid")
    status: PlaybookManagementStatus
    reason: str = Field(min_length=1, max_length=1000)
    requested_by: UUID
    requested_at: datetime
    # auth-erp SELF_MANAGEMENT_ACK_VERSION at request time (the accepted wording).
    ack_version: str
    decided_by: Optional[UUID] = None
    decided_at: Optional[datetime] = None
    note: Optional[str] = Field(default=None, max_length=1000)


class PlaybookManagementOut(BaseModel):
    """Tenant view of the request (GET /companies/playbook-management)."""
    self_managed: bool
    status: Optional[PlaybookManagementStatus] = None
    reason: Optional[str] = None
    requested_at: Optional[datetime] = None
    decided_at: Optional[datetime] = None
    note: Optional[str] = None


class PlaybookManagementRequestIn(BaseModel):
    """Tenant ADMIN request body. `accept_responsibility` must be literally
    true: missing or false is a 422 and nothing is stored (doc 70 §7.1)."""
    reason: str
    accept_responsibility: Literal[True]

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        v = v.strip()
        if not 1 <= len(v) <= 1000:
            raise ValueError("reason must be 1..1000 characters")
        return v


class PlaybookManagementDecisionIn(BaseModel):
    """Superadmin decision body."""
    decision: Literal["APPROVE", "DENY", "REVOKE"]
    note: Optional[str] = Field(default=None, max_length=1000)


class AdminCompanyOut(CompanyOut):
    """Superadmin company list/detail. `playbook_management_status` and
    `playbooks_unsimulated` are filled by auth-erp from the raw column; the
    two names are filled on the detail only (doc 70 D3)."""
    playbook_management_status: Literal["UPLINK", "PENDING", "SELF_MANAGED"] = "UPLINK"
    playbooks_unsimulated: int = 0
    playbook_management: Optional[PlaybookManagement] = None
    playbook_management_requested_by_name: Optional[str] = None
    playbook_management_decided_by_name: Optional[str] = None

    @field_validator("playbook_management", mode="before")
    @classmethod
    def _tolerate_junk(cls, v):
        # A partial or junk stored value never makes validating an ORM company
        # raise (doc 70a Review Focus 2); the status is derived from the raw column.
        if v is None or isinstance(v, PlaybookManagement):
            return v
        try:
            return PlaybookManagement.model_validate(v)
        except ValidationError:
            return None
