"""T3 PB-30: a definition's run_order beats the purpose default; core_first wins a conflict."""

import pytest

from database_utils.models.isp import PURPOSE_ACTIVATION, PURPOSE_REACTIVATION
from database_utils.utils.provisioning_resolution import ResolvedNode
from database_utils.utils.provisioning_runs import create_run, order_for_purpose


def _nodes(*positions):
    return [ResolvedNode(position=p, item_id=p, serial_number=None, mac_address=None,
                         device_type_id=None, device_type_name=str(p), category_key=None,
                         category_tier=None, mgmt_host=None, mgmt_port=None,
                         playbook_id=f"pb{p}") for p in positions]


def _defs(**orders):
    return {f"pb{p}": ({"run_order": o} if o else {}) for p, o in ((int(k[1:]), v) for k, v in orders.items())}


@pytest.mark.parametrize("purpose,order,expected", [
    (PURPOSE_ACTIVATION, None, [4, 3, 0]),
    (PURPOSE_ACTIVATION, "core_first", [4, 3, 0]),
    (PURPOSE_ACTIVATION, "edge_first", [0, 3, 4]),
    (PURPOSE_REACTIVATION, None, [0, 3, 4]),
    (PURPOSE_REACTIVATION, "core_first", [4, 3, 0]),
    (PURPOSE_REACTIVATION, "edge_first", [0, 3, 4]),
])
def test_matrix(purpose, order, expected):
    defs = _defs(p0=order, p3=None, p4=None)
    assert [n.position for n in order_for_purpose(_nodes(0, 3, 4), purpose, defs)] == expected


def test_mixed_core_first_wins():
    defs = _defs(p0="edge_first", p3=None, p4="core_first")
    for purpose in (PURPOSE_ACTIVATION, PURPOSE_REACTIVATION):
        assert [n.position for n in order_for_purpose(_nodes(0, 3, 4), purpose, defs)] == [4, 3, 0]


def test_no_definitions_is_todays_rule():
    assert [n.position for n in order_for_purpose(_nodes(0, 3, 4), PURPOSE_ACTIVATION)] == [4, 3, 0]
    assert [n.position for n in order_for_purpose(_nodes(0, 3, 4), "SUSPENSION", {})] == [0, 3, 4]


@pytest.fixture()
def csr(db, plant):
    for key in ("olt", "router", "onu"):
        plant.playbooks[f"{key}-activation"].definition = {
            "preconditions": [{"name": "p", "driver": "telnet", "template": "x", "read_only": True}],
            "configuration": [{"name": "c", "driver": "telnet", "template": "x"}],
            "rollback": [{"name": "r", "driver": "telnet", "template": "x", "undoes": "c"}]}
    db.flush()
    return plant


def _shape(run, phase):
    return [e["category_key"] for e in run.plan if e["phase"] == phase]


def test_edge_first_activation_plan_and_core_first_rollback_plan(db, csr):
    for pb in csr.playbooks.values():
        pb.definition = pb.definition | {"run_order": "edge_first"}
    db.flush()
    run = create_run(db, csr.service, PURPOSE_ACTIVATION, dry_run=True)
    assert _shape(run, "CONFIGURATION") == ["onu", "olt", "router"]
    # the dry-run rollback entries are the reverse of the configuration order
    assert _shape(run, "ROLLBACK") == ["router", "olt", "onu"]


def test_definition_round_trip_keeps_run_order():
    from database_utils.schemas.playbook import PlaybookCreate
    pc = PlaybookCreate(name="x", definition={"configuration": [
        {"name": "c", "driver": "simulator", "template": "x"}], "run_order": "core_first"})
    assert pc.definition.model_dump()["run_order"] == "core_first"
