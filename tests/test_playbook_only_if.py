"""T3 PB-31: only_if tokens resolve like every other token (fail closed)."""
import pytest

from database_utils.models.isp import PURPOSE_ACTIVATION
from database_utils.utils.provisioning_resolution import ResolutionError
from database_utils.utils.provisioning_runs import create_run


def _def(value):
    return {"configuration": [{
        "name": "c", "driver": "simulator", "template": "ok",
        "only_if": {"value": value, "equals": "PPPOE"}}]}


def _bind(db, plant, value):
    plant.playbooks["onu-activation"].definition = _def(value)
    db.flush()


def test_only_if_token_unresolved_fails_resolution(db, plant):
    _bind(db, plant, "{{service_plan.access_scheme}}")
    with pytest.raises(ResolutionError) as exc:
        create_run(db, plant.service, PURPOSE_ACTIVATION, dry_run=True)
    assert exc.value.code == "RESOLUTION_FAILED"
    assert [(e["code"], e["token"]) for e in exc.value.errors] == [
        ("UNRESOLVED_TOKEN", "service_plan.access_scheme")]


def test_only_if_default_filter_resolves(db, plant):
    _bind(db, plant, '{{service_plan.access_scheme | default:"PPPOE"}}')
    assert create_run(db, plant.service, PURPOSE_ACTIVATION, dry_run=True).id
