"""T3 PB-09 / PB-31 / PB-32 / PB-30 schema rules: read_only, only_if, capture code, run_order."""
import pytest
from pydantic import ValidationError

from database_utils.schemas.client_service import ClientServiceProvisionIn
from database_utils.schemas.playbook import PlaybookDefinition, playbook_warnings


def _cfg():
    return {"name": "cfg", "driver": "simulator", "template": "x"}


def _pre(name="chk", **kw):
    return {"name": name, "driver": "ssh", "template": "show x"} | kw


def _d(**kw):
    return {"configuration": [_cfg()]} | kw


def _err(definition, code):
    with pytest.raises(ValidationError) as exc:
        PlaybookDefinition.model_validate(definition)
    assert code in str(exc.value), str(exc.value)


# ------------------------------------------------------------------ read_only

def test_valid_ssh_precondition_passes_and_round_trips():
    d = PlaybookDefinition.model_validate(_d(preconditions=[_pre(read_only=True)]))
    assert d.preconditions[0].read_only is True
    again = PlaybookDefinition.model_validate(d.model_dump())
    assert again.preconditions[0].read_only is True


def test_read_only_defaults_false():
    assert PlaybookDefinition.model_validate(_d(preconditions=[_pre()])).preconditions[0].read_only is False


@pytest.mark.parametrize("phase", ["configuration", "verification"])
def test_read_only_outside_preconditions(phase):
    _err({"configuration": [_cfg()], phase: [_pre("other", read_only=True)]} if phase == "verification"
         else {"configuration": [_cfg() | {"read_only": True}]}, "PHASE_FIELD_NOT_ALLOWED")


def test_read_only_in_rollback():
    _err(_d(rollback=[_pre("rb", read_only=True)]), "PHASE_FIELD_NOT_ALLOWED")


@pytest.mark.parametrize("step", [
    {"name": "t", "driver": "tr069", "request": {"action": "get"}},
    {"name": "t", "driver": "snmp", "template": "get x"},
    {"name": "t", "driver": "http", "request": {"method": "POST", "url": "http://x"}},
    {"name": "t", "driver": "http", "request": {"url": "http://x"}},  # default POST
    {"name": "t", "driver": "onu_web", "request": {"action": "status", "hosts": ["10.0.0.1"]}},
])
def test_read_only_driver_refusals(step):
    _err(_d(preconditions=[step | {"read_only": True}]), "READ_ONLY_NOT_ALLOWED")


@pytest.mark.parametrize("method", ["GET", "get", "HEAD"])
def test_read_only_http_get_ok(method):
    PlaybookDefinition.model_validate(_d(preconditions=[
        {"name": "t", "driver": "http", "request": {"method": method, "url": "http://x"},
         "read_only": True}]))


@pytest.mark.parametrize("text", [
    "show {{secret.k}}", "login {{acs.url}}", "x {{credential.token}}",
    "x {{input.wifi_password}}", "x {{ secret.k | upper }}",
])
def test_read_only_uses_secret(text):
    _err(_d(secrets=[{"key": "k", "length": 8}], preconditions=[_pre(template=text, read_only=True)]),
         "READ_ONLY_USES_SECRET")


def test_read_only_declared_secret_input_refused():
    _err(_d(variables=[{"key": "pin", "secret": True}],
            preconditions=[_pre(template="x {{input.pin}}", read_only=True)]), "READ_ONLY_USES_SECRET")


def test_read_only_plain_tokens_ok():
    PlaybookDefinition.model_validate(_d(preconditions=[
        _pre(template="show {{service.pppoe_user}} {{client.code}}", read_only=True)]))


def test_manual_step_refuses_read_only():
    _err(_d(configuration=[{"name": "m", "driver": "manual", "read_only": True,
                            "manual": {"instructions": "do it"}}]), "MANUAL_FIELD_NOT_ALLOWED")


def test_warning_for_unmarked_precondition():
    d = _d(preconditions=[_pre("a"), _pre("b", read_only=True)])
    codes = [(w["code"], w.get("step")) for w in playbook_warnings(d)]
    assert ("PRECONDITION_NOT_READ_ONLY", "a") in codes
    assert ("PRECONDITION_NOT_READ_ONLY", "b") not in codes


# -------------------------------------------------------------------- only_if

def _oi(**kw):
    return {"value": "{{service_plan.access_scheme}}", "equals": "PPPOE"} | kw


def test_only_if_valid_and_round_trips():
    d = PlaybookDefinition.model_validate(_d(configuration=[_cfg() | {"only_if": _oi(
        value='{{service_plan.access_scheme | default:"PPPOE"}}')}]))
    assert d.configuration[0].only_if.equals == "PPPOE"
    assert PlaybookDefinition.model_validate(d.model_dump()).configuration[0].only_if.not_equals is None


@pytest.mark.parametrize("only_if", [
    {"value": "{{service_plan.a}}{{service.b}}", "equals": "x"},   # two tokens
    {"value": "plain", "equals": "x"},
    {"value": "{{secret.k}}", "equals": "x"},
    {"value": "{{input.k}}", "equals": "x"},                        # run state namespace
    {"value": "{{capture.k}}", "equals": "x"},
    {"value": "{{service.a}}", "equals": "x", "not_equals": "y"},   # both
    {"value": "{{service.a}}"},                                      # neither
    {"value": "{{service.a}}", "equals": "x" * 65},
    {"value": "{{service.a}}", "equals": "{{client.x}}"},
    {"value": "{{service.a}}", "equals": "x", "other": 1},
])
def test_only_if_validation_table(only_if):
    _err(_d(configuration=[_cfg() | {"only_if": only_if}]), "")


def test_only_if_not_equals_ok_in_preconditions_and_verification():
    PlaybookDefinition.model_validate(_d(
        preconditions=[_pre(only_if=_oi(equals=None, not_equals="STATIC"))],
        verification=[_pre("v", only_if=_oi())]))


def test_only_if_refused_in_rollback():
    _err(_d(rollback=[_pre("rb", only_if=_oi())]), "PHASE_FIELD_NOT_ALLOWED")


def test_only_if_refused_on_manual():
    _err(_d(configuration=[{"name": "m", "driver": "manual", "only_if": _oi(),
                            "manual": {"instructions": "do it"}}]), "MANUAL_FIELD_NOT_ALLOWED")


# ------------------------------------------------------------- capture code

def _cap(**kw):
    return {"key": "k", "regex": "(\\d+)"} | kw


def _with_cap(c):
    return _d(verification=[_pre("v", capture=[c])])


def test_capture_code_valid():
    d = PlaybookDefinition.model_validate(_with_cap(_cap(code="PPPOE_ALREADY_ACTIVE")))
    assert d.verification[0].capture[0].code == "PPPOE_ALREADY_ACTIVE"


@pytest.mark.parametrize("code", ["lower", "AB", "1ABC", "A" * 42, "BAD-CODE"])
def test_capture_code_pattern(code):
    _err(_with_cap(_cap(code=code)), "code")


def test_capture_code_with_all_refused():
    _err(_with_cap(_cap(all=True, code="SOME_CODE")), "takes no code")


# ------------------------------------------------------------------ run_order

@pytest.mark.parametrize("value", [None, "core_first", "edge_first"])
def test_run_order_round_trip(value):
    d = PlaybookDefinition.model_validate(_d(**({} if value is None else {"run_order": value})))
    assert d.run_order == value
    assert PlaybookDefinition.model_validate(d.model_dump()).run_order == value


def test_run_order_bad_value():
    _err(_d(run_order="sideways"), "run_order")


def test_provision_in_accepts_precheck():
    assert ClientServiceProvisionIn(mode="PRECHECK").mode == "PRECHECK"
    with pytest.raises(ValidationError):
        ClientServiceProvisionIn(mode="BOGUS")


# ------------------------------------------------------------- review fixes

@pytest.mark.parametrize("code", ["COMMAND_TIMEOUT", "DEVICE_BUSY", "CONNECT_TIMEOUT", "AUTH_FAILED",
                                  "THRESHOLD_VIOLATED", "CAPTURE_NOT_FOUND", "VALIDATION_FAILED",
                                  "STEP_FAILED"])
def test_capture_code_engine_collision_refused(code):
    _err(_with_cap(_cap(code=code)), "engine failure code")


def test_read_only_connection_request_refused():
    _err(_d(preconditions=[{"name": "t", "driver": "connection_request", "request": {"serial": "x"}, "read_only": True}]),
         "READ_ONLY_NOT_ALLOWED")


def test_read_only_config_mode_refused():
    d = _d(preconditions=[_pre(read_only=True, config_mode=True)],
           session={"config_command": "configure terminal"})
    _err(d, "config_mode")
