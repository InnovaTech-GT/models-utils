# schemas/permission.py
from pydantic import BaseModel, field_validator, ConfigDict
from typing import Optional
from uuid import UUID


class PermissionBase(BaseModel):
    name: str
    resource: str
    action: str
    description: Optional[str] = None

    @field_validator('name')
    @classmethod
    def validate_name_format(cls, v):
        # The action may have dots of its own (`payments.void.request`).
        resource, _, action = v.partition('.')
        if not resource or not all(action.split('.')):
            raise ValueError('Permission name must follow pattern: resource.action')
        return v


class PermissionCreate(PermissionBase):
    pass


class PermissionUpdate(BaseModel):
    """Used for PATCH - all fields optional"""
    name: Optional[str] = None
    resource: Optional[str] = None
    action: Optional[str] = None
    description: Optional[str] = None


class PermissionOut(PermissionBase):
    id: UUID

    model_config = ConfigDict(from_attributes=True)
