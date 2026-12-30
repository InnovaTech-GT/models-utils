"""Every seeded permission must serialize: one that does not breaks GET /roles/ for everyone."""
import importlib.util
import pathlib
import uuid

import pytest
from pydantic import ValidationError

from database_utils.schemas.permission import PermissionCreate, PermissionOut

_SEED = pathlib.Path(__file__).parent.parent / "alembic/seeds/rbac_seed.py"


def test_every_seeded_permission_serializes():
    spec = importlib.util.spec_from_file_location("rbac_seed_names_test", _SEED)
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    names = [PermissionOut(id=uuid.uuid4(), **p).name for p in seed.PERMISSIONS_DATA]
    assert "payments.void.request" in names


@pytest.mark.parametrize("name", ["clients", ".read", "clients.", "payments..request"])
def test_a_name_without_resource_or_action_is_refused(name):
    with pytest.raises(ValidationError):
        PermissionCreate(name=name, resource="r", action="a")
