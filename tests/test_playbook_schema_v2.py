"""Playbook format v2 (doc 42 §4, §10.1, §14.1): phases, session, captures,
secrets, outputs, the legacy normalizer and the save-time rules."""
import copy
from datetime import datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from database_utils.schemas.playbook import (
    SESSION_PROBE_STEP,
    PlaybookDefinition,
    PlaybookOut,
    PlaybookVariable,
    ProvisioningJobOut,
    job_steps,
    mask_log_outputs,
    normalize_definition,
    playbook_warnings,
    sensitive_capture_keys,
    shared_device_wait_errors,
)


def _step(name, **kw):
    return {"name": name, "driver": "simulator", "template": "x"} | kw


def _cli(name, **kw):
    return {"name": name, "driver": "telnet", "template": "show x"} | kw


def _v2(**kw):
    return {"configuration": [_step("cfg")]} | kw


def _err(definition, code):
    with pytest.raises(ValidationError) as exc:
        PlaybookDefinition.model_validate(definition)
    assert code in str(exc.value), str(exc.value)


# ----------------------------------------------------------------- normalizer

def test_v2_input_is_returned_unchanged():
    d = _v2(rollback=[_step("rb")])
    assert normalize_definition(copy.deepcopy(d)) == d


def test_normalizer_is_idempotent():
    legacy = {"steps": [_step("a", on_failure=[_step("undo-a")])],
              "rollback": []}
    once = normalize_definition(legacy)
    assert normalize_definition(once) == once


def test_legacy_steps_become_configuration():
    out = normalize_definition({"variables": [], "steps": [_step("a"), _step("b")]})
    assert "steps" not in out
    assert [s["name"] for s in out["configuration"]] == ["a", "b"]
    assert out["preconditions"] == [] and out["verification"] == []
    assert out["outputs"] == [] and out["secrets"] == []
    assert out["variables"] == []


def test_on_failure_becomes_undoes_gated_rollback_in_reverse():
    out = normalize_definition({"steps": [
        _step("a", on_failure=[_step("undo-a")]),
        _step("b", on_failure=[_step("undo-b1"), _step("undo-b2")]),
        _step("c"),
    ], "rollback": [_step("legacy")]})
    assert all("on_failure" not in s for s in out["configuration"])
    assert [(s["name"], s["undoes"]) for s in out["rollback"]] == [
        ("undo-b1", "b"), ("undo-b2", "b"), ("undo-a", "a")]


def test_legacy_rollback_is_kept_without_undoes():
    out = normalize_definition({"steps": [_step("a")], "rollback": [_step("r")]})
    assert out["rollback"] == [_step("r")]


def test_rollback_names_are_made_unique_across_phases():
    out = normalize_definition({"steps": [_step("s", on_failure=[_step("s")])]})
    names = [s["name"] for s in out["configuration"] + out["rollback"]]
    assert len(set(names)) == 2
    PlaybookDefinition.model_validate(out)


def test_the_connectivity_definition_shape_normalizes():
    conn = {"variables": [], "steps": [
        {"name": "probe", "driver": "ping", "template": "{{device.mgmt_host}}",
         "timeout_seconds": 10}]}
    model = PlaybookDefinition.model_validate(conn)
    assert [s.name for s in model.configuration] == ["probe"]


def test_steps_mirror_round_trip_passes():
    model = PlaybookDefinition.model_validate(_v2())
    mirror = model.model_dump() | {"steps": model.model_dump()["configuration"]}
    again = PlaybookDefinition.model_validate(mirror)
    assert again.configuration[0].name == "cfg"


def test_edited_steps_next_to_configuration_are_refused():
    _err(_v2(steps=[_step("edited")]), "LEGACY_STEPS_CONFLICT")


def test_empty_steps_next_to_configuration_is_v2():
    PlaybookDefinition.model_validate(_v2(steps=[]))


# ----------------------------------------------------------------- shape

def test_stored_dump_is_v2_and_has_no_steps():
    dumped = PlaybookDefinition.model_validate({"steps": [_step("a")]}).model_dump()
    assert "steps" not in dumped
    assert set(dumped) >= {"variables", "computed", "session", "secrets", "preconditions",
                           "configuration", "verification", "rollback", "outputs"}


def test_out_schema_carries_a_read_only_steps_mirror():
    import uuid

    from database_utils.utils.timezone_utils import now_gt
    out = PlaybookOut.model_validate({
        "id": uuid.uuid4(), "company_id": uuid.uuid4(), "version": 1,
        "created_at": now_gt(), "name": "p",
        "definition": _v2(), "is_active": True,
    })
    dumped = out.model_dump()["definition"]
    assert dumped["steps"] == dumped["configuration"]


def test_configuration_is_required():
    _err({"configuration": []}, "at least one")
    _err({"preconditions": [_step("p")]}, "at least one")


def test_names_are_unique_across_all_phases():
    _err(_v2(verification=[_step("cfg")]), "unique")


def test_the_probe_name_is_reserved():
    _err(_v2(preconditions=[_step(SESSION_PROBE_STEP)]), "reserved")


def test_idempotent_round_trips():
    d = {"configuration": [_step("a", idempotent=True)]}
    dumped = PlaybookDefinition.model_validate(d).model_dump()
    assert dumped["configuration"][0]["idempotent"] is True


def test_label_and_hint_are_static_and_bounded():
    PlaybookDefinition.model_validate(
        {"configuration": [_step("a", label="Autorizar ONU", hint="Revise la fibra")]})
    _err({"configuration": [_step("a", label="ONU {{cpe.serial}}")]}, "token")
    _err({"configuration": [_step("a", label="x" * 81)]}, "80")
    _err({"configuration": [_step("a", hint="x" * 201)]}, "200")


# ----------------------------------------------------------------- placement

def test_undoes_only_in_rollback():
    _err(_v2(verification=[_step("v", undoes="cfg")]), "PHASE_FIELD_NOT_ALLOWED")
    PlaybookDefinition.model_validate(_v2(rollback=[_step("r", undoes="cfg")]))


def test_undoes_names_a_configuration_step():
    _err(_v2(rollback=[_step("r", undoes="nope")]), "UNDOES_UNKNOWN_STEP")


def test_capture_not_in_rollback():
    cap = [{"key": "x", "regex": "(a)"}]
    _err(_v2(rollback=[_step("r", capture=cap)]), "PHASE_FIELD_NOT_ALLOWED")


def test_wait_until_placement():
    w = {"tries": 3, "interval_seconds": 10}
    PlaybookDefinition.model_validate(_v2(verification=[_step("v", wait_until=w)]))
    PlaybookDefinition.model_validate(_v2(preconditions=[_step("p", wait_until=w)]))
    _err({"configuration": [_step("c", wait_until=w)]}, "PHASE_FIELD_NOT_ALLOWED")
    _err(_v2(rollback=[_step("r", wait_until=w)]), "PHASE_FIELD_NOT_ALLOWED")
    tr069 = {"name": "set-wifi", "driver": "tr069", "request": {"op": "x"}, "wait_until": w}
    PlaybookDefinition.model_validate({"configuration": [tr069]})


def test_wait_until_bounds():
    _err(_v2(verification=[_step("v", wait_until={"tries": 1, "interval_seconds": 5})]), "")
    _err(_v2(verification=[_step("v", wait_until={"tries": 30, "interval_seconds": 60})]),
         "600")


def test_shared_device_wait_ceiling():
    ok = PlaybookDefinition.model_validate(
        _v2(verification=[_step("v", wait_until={"tries": 12, "interval_seconds": 10})]))
    assert shared_device_wait_errors(ok.model_dump()) == []
    long = PlaybookDefinition.model_validate(
        _v2(verification=[_step("v", wait_until={"tries": 18, "interval_seconds": 10})]))
    errors = shared_device_wait_errors(long.model_dump())
    assert [e["code"] for e in errors] == ["WAIT_TOO_LONG_FOR_SHARED_DEVICE"]


def test_config_mode_needs_a_config_command():
    d = {"configuration": [_cli("c", config_mode=True)]}
    _err(d, "CONFIG_COMMAND_REQUIRED")
    PlaybookDefinition.model_validate(d | {"session": {"config_command": "configure"}})
    _err({"configuration": [_step("c", config_mode=True)],
          "session": {"config_command": "configure"}}, "PHASE_FIELD_NOT_ALLOWED")
    _err(_v2(verification=[_cli("v", config_mode=True)], session={"config_command": "c"}),
         "PHASE_FIELD_NOT_ALLOWED")


def test_session_defaults():
    model = PlaybookDefinition.model_validate(_v2(session={"enable": {}}))
    assert model.session.enable.command == "enable"
    assert model.session.enable.password_prompt == "ssword"
    assert model.session.enable.enabled_prompt == "#"
    assert model.session.exit_command == "exit"
    assert model.session.error_patterns is None
    assert model.session.busy_patterns == []


# ----------------------------------------------------------------- validation + capture

@pytest.mark.parametrize("phase", ["preconditions", "verification", "rollback"])
def test_guard_and_idempotent_are_configuration_only(phase):
    guard = {"template": "show x", "when_met": "skip", "validation": {"expect_contains": "x"}}
    _err(_v2(**{phase: [_step("s", precondition=guard)]}), "PHASE_FIELD_NOT_ALLOWED")
    _err(_v2(**{phase: [_step("s", idempotent=True)]}), "PHASE_FIELD_NOT_ALLOWED")


@pytest.mark.parametrize("good", ["\\(?=x", "\\\\1", "a\\(?<n"])
def test_escaped_text_is_not_refused_as_a_construct(good):
    PlaybookDefinition.model_validate(_v2(preconditions=[_step("p", validation={"expect_regex": good})]))


def test_rendered_validation_and_new_regex_checks():
    v = {"expect_regex": "ONU\\s*:\\s*{{device.out_slot}}", "expect_not_regex": "(?i)authed"}
    PlaybookDefinition.model_validate(_v2(preconditions=[_step("p", validation=v)]))


@pytest.mark.parametrize("bad", [
    "(?=a)b", "(?!a)b", "(?<=a)b", "(?<!a)b", "(a)\\1", "(?P<n>a)", "(?P=n)",
    "(", "a" * 257,
])
def test_regex_refusal_list(bad):
    _err(_v2(preconditions=[_step("p", validation={"expect_regex": bad})]),
         "REGEX_UNSUPPORTED")


@pytest.mark.parametrize("good", ["(?i)online", "(?m)^\\s*RECV", "(?ims)x", "(?:a|b)c"])
def test_leading_inline_flags_are_accepted(good):
    PlaybookDefinition.model_validate(_v2(preconditions=[_step("p", validation={"expect_regex": good})]))


def test_csr_regexes_are_accepted():
    caps = [
        {"key": "onu_serial", "regex": "(?i)\\b({{cpe.serial | alnum}})\\b", "type": "text"},
    ]
    ver = [
        {"key": "onu_state", "regex": "(?i)\\b(online|offline|los|dying_?gasp|auth_?fail\\w*)\\b",
         "type": "text", "equals": "online"},
        {"key": "rx_power", "regex": "(?m)^\\s*RECV POWER\\s*:\\s*(-?\\d+(?:\\.\\d+)?)",
         "type": "number", "min": -27, "max": -8, "unit": "dBm", "label": "Potencia RX"},
    ]
    PlaybookDefinition.model_validate({
        "preconditions": [_cli("onu-visible", capture=caps,
                               wait_until={"tries": 6, "interval_seconds": 10})],
        "configuration": [_cli("Authorize ONU", template="set {{capture.onu_serial}}")],
        "verification": [_cli("online", capture=ver[:1]), _cli("power", capture=ver[1:])],
    })


def test_capture_needs_exactly_one_group():
    _err(_v2(verification=[_step("v", capture=[{"key": "x", "regex": "abc"}])]), "group")
    _err(_v2(verification=[_step("v", capture=[{"key": "x", "regex": "(a)(b)"}])]), "group")


def test_capture_key_rules():
    _err(_v2(verification=[_step("v", capture=[{"key": "wifi_key", "regex": "(a)"}])]),
         "CAPTURE_SECRET_NAME")
    _err(_v2(verification=[_step("v", capture=[{"key": "Bad", "regex": "(a)"}])]), "key")
    two = [{"key": "x", "regex": "(a)"}]
    _err(_v2(preconditions=[_step("p", capture=two)], verification=[_step("v", capture=two)]),
         "declared twice")


def test_capture_limits():
    caps = [{"key": f"c{i}", "regex": "(a)"} for i in range(9)]
    _err(_v2(verification=[_step("v", capture=caps)]), "8")
    many = [_step(f"v{j}", capture=[{"key": f"c{j}_{i}", "regex": "(a)"} for i in range(8)])
            for j in range(5)]
    _err(_v2(verification=many), "32")


def test_thresholds():
    num = {"key": "p", "regex": "(-?\\d+)", "type": "number", "min": "{{computed.min_rx}}",
           "max": -8}
    PlaybookDefinition.model_validate(_v2(
        computed=[{"key": "min_rx", "expr": "0 - 27"}], verification=[_step("v", capture=[num])]))
    _err(_v2(verification=[_step("v", capture=[num | {"min": "{{a}} {{b}}"}])]), "token")
    _err(_v2(verification=[_step("v", capture=[num | {"min": "abc"}])]), "number")
    _err(_v2(verification=[_step("v", capture=[num | {"equals": "x"}])]), "text")
    _err(_v2(verification=[_step("v", capture=[{"key": "s", "regex": "(a)", "type": "text",
                                                "min": 1}])]), "number")
    _err(_v2(verification=[_step("v", capture=[num | {"min": 0, "max": -8}])]), "min")


def test_capture_before_use():
    cap = [{"key": "x", "regex": "(a)"}]
    PlaybookDefinition.model_validate({
        "preconditions": [_step("p", capture=cap)],
        "configuration": [_step("c", template="use {{capture.x}}")],
    })
    _err({"configuration": [_step("c", template="use {{capture.x}}")],
          "verification": [_step("v", capture=cap)]}, "CAPTURE_UNDECLARED")
    _err({"configuration": [_step("c", template="use {{capture.x}}", capture=cap)]},
         "CAPTURE_UNDECLARED")


def test_rollback_reads_a_precondition_capture():
    PlaybookDefinition.model_validate({
        "preconditions": [_step("p", capture=[{"key": "before", "regex": "(a)"}])],
        "configuration": [_step("c")],
        "rollback": [_step("r", template="restore {{capture.before}}", undoes="c")],
    })


# ----------------------------------------------------------------- secrets + outputs

def _wifi(**out):
    return {
        "secrets": [{"key": "wifi_key", "length": 12}],
        "configuration": [{"name": "set-wifi", "driver": "tr069",
                           "request": {"op": "setParameterValues",
                                       "parameters": {"p": ["{{secret.wifi_key}}", "xsd:string"]}}}],
        "outputs": [{"key": "wifi_key", "label": "Clave WiFi", "value": "{{secret.wifi_key}}",
                     "audience": ["technician"], "shareable": True} | out],
    }


def test_a_secret_output_is_always_sensitive():
    model = PlaybookDefinition.model_validate(_wifi())
    out = model.outputs[0]
    assert out.sensitive is True and out.shareable is True
    _err(_wifi(sensitive=False), "sensitive")


def test_a_visible_secret_may_be_a_plain_output():
    d = _wifi(sensitive=False)
    d["secrets"][0]["visible"] = True
    out = PlaybookDefinition.model_validate(d).outputs[0]
    assert out.sensitive is False
    d2 = _wifi()  # visible, sensitive left unset: plain by default
    d2["secrets"][0]["visible"] = True
    assert PlaybookDefinition.model_validate(d2).outputs[0].sensitive is False
    d3 = _wifi(sensitive=True)  # and it may still be made sensitive
    d3["secrets"][0]["visible"] = True
    assert PlaybookDefinition.model_validate(d3).outputs[0].sensitive is True


def test_secret_must_be_declared():
    d = _wifi()
    d["secrets"] = []
    _err(d, "SECRET_UNDECLARED")


def test_secret_spec_bounds():
    d = _wifi()
    d["secrets"] = [{"key": "wifi_key", "length": 7}]
    _err(d, "length")
    d["secrets"] = [{"key": "wifi_key"}, {"key": "wifi_key"}]
    _err(d, "declared twice")
    assert PlaybookDefinition.model_validate(
        _wifi() | {"secrets": [{"key": "wifi_key"}]}).secrets[0].length == 12


def test_secret_mixed_into_text_is_refused():
    _err(_wifi(value="key={{secret.wifi_key}}"), "OUTPUT_SECRET_MIXED")
    _err(_wifi(value="{{secret.wifi_key | upper}}"), "OUTPUT_SECRET_MIXED")


def test_shareable_needs_the_technician_audience():
    _err(_wifi(audience=["office"]), "OUTPUT_SHARE_AUDIENCE")


def test_customer_is_a_valid_audience():
    cap = [{"key": "rx_power", "regex": "(-?\\d+)", "type": "number"}]
    base = _v2(verification=[_step("v", capture=cap)])
    out = {"key": "rx_power", "label": "Potencia", "value": "{{capture.rx_power}}",
           "audience": ["customer"]}
    model = PlaybookDefinition.model_validate(base | {"outputs": [out]})
    assert model.outputs[0].audience == ["customer"]


def test_a_customer_output_may_not_be_sensitive():
    _err(_wifi(audience=["technician", "customer"], sensitive=True),
         "OUTPUT_CUSTOMER_SENSITIVE")
    # A non-visible secret turns the output sensitive on its own.
    _err(_wifi(audience=["technician", "customer"]), "OUTPUT_CUSTOMER_SENSITIVE")


def test_a_visible_secret_reaches_the_customer():
    d = _wifi(audience=["technician", "customer"])
    d["secrets"][0]["visible"] = True
    out = PlaybookDefinition.model_validate(d).outputs[0]
    assert out.sensitive is False and "customer" in out.audience


def test_output_rules():
    cap = [{"key": "rx_power", "regex": "(-?\\d+)", "type": "number"}]
    base = _v2(verification=[_step("v", capture=cap)])
    out = {"key": "rx_power", "label": "Potencia", "value": "{{capture.rx_power}}",
           "unit": "dBm", "audience": ["technician", "office"]}
    model = PlaybookDefinition.model_validate(base | {"outputs": [out]})
    assert model.outputs[0].sensitive is False and model.outputs[0].shareable is False
    _err(base | {"outputs": [out | {"audience": []}]}, "audience")
    _err(base | {"outputs": [out | {"audience": ["boss"]}]}, "audience")
    _err(base | {"outputs": [out, out]}, "declared twice")
    _err(base | {"outputs": [out | {"value": "{{capture.nope}}"}]}, "CAPTURE_UNDECLARED")
    many = [out | {"key": f"o{i}"} for i in range(17)]
    _err(base | {"outputs": many}, "16")


def test_computed_is_scanned_in_every_phase_and_in_outputs():
    _err(_v2(rollback=[_step("r", template="{{computed.nope}}")]), "COMPUTE_NAME")
    _err(_v2(verification=[_step("v", validation={"expect_contains": "{{computed.nope}}"})]),
         "COMPUTE_NAME")
    _err(_v2(outputs=[{"key": "o", "label": "o", "value": "{{computed.nope}}",
                       "audience": ["office"]}]), "COMPUTE_NAME")
    cap = [{"key": "p", "regex": "(\\d+)", "type": "number", "min": "{{computed.nope}}"}]
    _err(_v2(verification=[_step("v", capture=cap)]), "COMPUTE_NAME")


# ----------------------------------------------------------------- job_steps / warnings

def test_job_steps_per_phase_and_flattened():
    d = PlaybookDefinition.model_validate(_v2(
        preconditions=[_cli("p")], verification=[_cli("v")], rollback=[_step("r")])).model_dump()
    assert [s["name"] for s in job_steps(d, "CONFIGURATION")] == ["cfg"]
    assert [s["name"] for s in job_steps(d, "ROLLBACK")] == ["r"]
    assert [s["name"] for s in job_steps(d, None)] == ["p", "cfg", "v"]
    probe = job_steps(d, "PRECONDITIONS", probe=True)
    assert [s["name"] for s in probe] == [SESSION_PROBE_STEP, "p"]
    assert probe[0]["driver"] == "telnet" and probe[0]["template"] == ""
    # Legacy input is normalized first.
    assert [s["name"] for s in job_steps({"steps": [_step("a")]}, "CONFIGURATION")] == ["a"]


def _codes(warnings):
    return [w["code"] for w in warnings]


def test_warnings():
    d = {"configuration": [_cli("c")]}
    assert "ROLLBACK_EMPTY" in _codes(playbook_warnings(d))
    assert "ROLLBACK_EMPTY" not in _codes(playbook_warnings({"configuration": [_step("c")]}))
    assert "ROLLBACK_WITHOUT_UNDOES" in _codes(playbook_warnings(d | {"rollback": [_cli("r")]}))
    assert "ENABLE_WITHOUT_SESSION" in _codes(
        playbook_warnings({"configuration": [_cli("c", template="enable")]}))
    assert "NOT_RESEND_SAFE" in _codes(playbook_warnings(d))
    assert "NOT_RESEND_SAFE" not in _codes(
        playbook_warnings({"configuration": [_cli("c", idempotent=True)]}))
    cpe = {"preconditions": [_cli("p")], "configuration": [_step("c")]}
    assert "CPE_NETWORK_PRECONDITION" in _codes(
        playbook_warnings(cpe, category_tier="EDGE", purpose="ACTIVATION"))
    assert "CPE_NETWORK_PRECONDITION" not in _codes(
        playbook_warnings(cpe, category_tier="EDGE", purpose="DEPROVISION"))
    assert "CPE_NETWORK_PRECONDITION" not in _codes(
        playbook_warnings(cpe, category_tier="CORE", purpose="ACTIVATION"))


def test_job_out_masks_sensitive_log_outputs():
    """doc 42 §10.1: a sensitive value never leaves the API, even from a
    child's job.log.outputs."""
    import uuid
    from datetime import datetime

    from database_utils.schemas.playbook import ProvisioningJobOut

    log = {"steps": [], "outputs": [
        {"key": "ip", "value": "10.1.4.84", "sensitive": True},
        {"key": "wifi_key", "value": None, "secret": True, "ref": "secret.wifi_key"},
        {"key": "power", "value": "-21", "sensitive": False},
    ]}
    out = ProvisioningJobOut(
        id=uuid.uuid4(), company_id=uuid.uuid4(), playbook_id=uuid.uuid4(),
        status="SUCCEEDED", attempts=1, max_attempts=3, triggered_by="USER",
        created_at=datetime.now(), log=log)
    assert [o["value"] for o in out.log["outputs"]] == [None, None, "-21"]
    assert "10.1.4.84" not in out.model_dump_json()
    assert log["outputs"][0]["value"] == "10.1.4.84"  # the stored log is untouched


# ----------------------------------------------------------------- sensitive captures

def test_sensitive_capture_keys_are_the_captures_a_non_secret_sensitive_output_reads():
    d = {"outputs": [
        {"key": "ip", "value": "{{ capture.ip }}/{{capture.mask}}", "sensitive": True},
        {"key": "rx", "value": "{{capture.rx}}"},
        {"key": "wifi", "value": "{{secret.wifi_key}}", "sensitive": True},
    ]}
    assert sensitive_capture_keys(d) == ["ip", "mask"]
    assert sensitive_capture_keys({}) == []


def test_mask_log_outputs_blanks_sensitive_captures_everywhere():
    log = {"sensitive_captures": ["ip"], "captures": {"ip": "10.0.0.9", "rx": "-20"},
           "steps": [{"name": "a", "captures": {"ip": "10.0.0.9"}}, {"name": "b"}],
           "rollback_steps": [{"name": "r", "captures": {"rx": "-20"}}],
           "outputs": [{"key": "ip", "value": "10.0.0.9", "sensitive": True}]}
    out = mask_log_outputs(log)
    assert out["captures"] == {"ip": None, "rx": "-20"}
    assert out["steps"] == [{"name": "a", "captures": {"ip": None}}, {"name": "b"}]
    assert out["rollback_steps"][0]["captures"] == {"rx": "-20"}
    assert out["outputs"][0]["value"] is None
    assert log["captures"]["ip"] == "10.0.0.9", "the stored log is not mutated"


# ----------------------------------------------------------------- `all` captures

_HOSTS = {"key": "hosts", "regex": r"lease ([\d.]+)", "all": True}


def test_an_all_capture_is_text_without_thresholds():
    base = _v2(verification=[_step("v", capture=[_HOSTS])],
               outputs=[{"key": "hosts", "label": "Equipos conectados",
                         "value": "{{capture.hosts}}", "audience": ["customer"]}])
    model = PlaybookDefinition.model_validate(base)
    assert model.verification[0].capture[0].all is True
    _err(_v2(verification=[_step("v", capture=[_HOSTS | {"type": "number"}])]),
         "must be text")
    _err(_v2(verification=[_step("v", capture=[_HOSTS | {"equals": "x"}])]),
         "no threshold")


def test_an_all_capture_may_not_reach_a_command():
    # Its value is multi-line: inside a command it would be command injection.
    _err(_v2(configuration=[_step("c", capture=[_HOSTS]),
                            _step("c2", template="ping {{capture.hosts}}")]),
         "CAPTURE_ALL_IN_STEP")


def test_gate_capture_items_gates_each_item():
    from database_utils.utils.playbook_render import gate_capture_items
    assert gate_capture_items(["10.0.0.1", "10.0.0.2"]) == "10.0.0.1\n10.0.0.2"
    assert gate_capture_items([]) == ""           # nobody connected is an answer
    assert gate_capture_items(["ok", "con espacio"]) is None   # one bad item refuses the lot
    assert len(gate_capture_items([f"h{i}" for i in range(80)]).splitlines()) == 50


# --- doc 67: best-effort steps (on_failure "warn") and expect_disconnect ---

def _cfg(**step):
    base = {"name": "catv", "driver": "telnet", "template": "config catv disable\nreboot"}
    return {"configuration": [base | step]}


def test_warn_step_with_wait_until_in_configuration_is_valid():
    d = PlaybookDefinition.model_validate(_cfg(on_failure="warn", expect_disconnect=True,
                                               wait_until={"tries": 3, "interval_seconds": 20}))
    s = d.configuration[0]
    assert s.on_failure == "warn" and s.expect_disconnect


def test_new_step_fields_default_to_today():
    s = PlaybookDefinition.model_validate(_cfg()).configuration[0]
    assert s.on_failure is None and s.expect_disconnect is False


def test_wait_until_still_refused_on_a_hard_cli_configuration_step():
    with pytest.raises(ValidationError, match="PHASE_FIELD_NOT_ALLOWED"):
        PlaybookDefinition.model_validate(_cfg(wait_until={"tries": 3, "interval_seconds": 20}))


def test_on_failure_only_warn():
    with pytest.raises(ValidationError):
        PlaybookDefinition.model_validate(_cfg(on_failure="ignore"))


def test_on_failure_refused_in_preconditions_and_rollback():
    for phase in ("preconditions", "rollback"):
        d = _cfg() | {phase: [{"name": "x", "driver": "telnet", "template": "a", "on_failure": "warn"}]}
        with pytest.raises(ValidationError, match="PHASE_FIELD_NOT_ALLOWED"):
            PlaybookDefinition.model_validate(d)


def test_on_failure_and_expect_disconnect_refused_on_manual():
    for extra in ({"on_failure": "warn"}, {"expect_disconnect": True}):
        d = {"configuration": [{"name": "m", "driver": "manual",
                                "manual": {"instructions": "do it"}} | extra]}
        with pytest.raises(ValidationError, match="MANUAL_FIELD_NOT_ALLOWED"):
            PlaybookDefinition.model_validate(d)


def test_expect_disconnect_cli_only_and_not_in_rollback():
    with pytest.raises(ValidationError, match="PHASE_FIELD_NOT_ALLOWED"):
        PlaybookDefinition.model_validate({"configuration": [
            {"name": "x", "driver": "simulator", "template": "a", "expect_disconnect": True}]})
    with pytest.raises(ValidationError, match="PHASE_FIELD_NOT_ALLOWED"):
        PlaybookDefinition.model_validate(_cfg() | {"rollback": [
            {"name": "r", "driver": "telnet", "template": "a", "expect_disconnect": True}]})


def test_rollback_cannot_undo_a_warn_step():
    d = _cfg(on_failure="warn") | {"rollback": [{"name": "r", "driver": "telnet",
                                                  "template": "config catv enable", "undoes": "catv"}]}
    with pytest.raises(ValidationError, match="PHASE_FIELD_NOT_ALLOWED"):
        PlaybookDefinition.model_validate(d)


def test_warn_only_playbook_has_no_rollback_empty_warning():
    assert not [w for w in playbook_warnings(_cfg(on_failure="warn")) if w["code"] == "ROLLBACK_EMPTY"]
    assert [w for w in playbook_warnings(_cfg()) if w["code"] == "ROLLBACK_EMPTY"]


def test_legacy_on_failure_list_still_converted_but_warn_string_is_not():
    legacy = {"steps": [{"name": "a", "driver": "simulator", "template": "x", "on_failure": "warn"}],
              "rollback": [{"name": "r", "driver": "simulator", "template": "y"}]}
    out = normalize_definition(legacy)
    assert out["configuration"][0]["on_failure"] == "warn"
    assert [r["name"] for r in out["rollback"]] == ["r"]
    comp = {"steps": [{"name": "a", "driver": "simulator", "template": "x",
                       "on_failure": [{"name": "u", "driver": "simulator", "template": "z"}]}]}
    out = normalize_definition(comp)
    assert "on_failure" not in out["configuration"][0]
    assert out["rollback"][0]["undoes"] == "a"

# ----------------------------------------------------- input length limits (6.25.2)

_WIFI_VAR = {"key": "wifi_password", "label": "tu nueva clave WiFi", "type": "TEXT",
             "required": True, "default": None, "min_length": 8, "max_length": 63}


@pytest.mark.parametrize("bad", [
    {"type": "NUMBER", "min_length": 1},
    {"min_length": 10, "max_length": 8},
    {"max_length": 65},
    {"min_length": 0},
])
def test_input_length_limits_are_refused(bad):
    with pytest.raises(ValidationError):
        PlaybookVariable.model_validate(_WIFI_VAR | bad)


def test_the_wifi_password_input_keeps_its_limits():
    definition = {"variables": [_WIFI_VAR],
                  "configuration": [{"name": "set-wifi-password", "driver": "tr069",
                                     "request": {"op": "setParameterValues", "parameters": {
                                         "p": ["{{input.wifi_password}}", "xsd:string"]}}}]}
    dumped = PlaybookDefinition.model_validate(definition).model_dump()["variables"][0]
    assert (dumped["min_length"], dumped["max_length"]) == (8, 63)


def test_job_out_masks_secret_variables():
    job = ProvisioningJobOut.model_validate({
        "id": uuid4(), "company_id": uuid4(), "playbook_id": uuid4(), "status": "QUEUED",
        "attempts": 0, "max_attempts": 3, "triggered_by": "USER", "created_at": datetime.now(),
        "variables": {"input.wifi_password": "Prueba2026!", "input.vlan": 10}})
    assert job.variables == {"input.wifi_password": "***", "input.vlan": 10}


# ------------------------------- security audit #96 review: stored rows + declared secrets

def _out(definition):
    return PlaybookOut.model_validate({
        "id": uuid4(), "company_id": uuid4(), "version": 1, "created_at": datetime.now(),
        "name": "p", "definition": definition, "is_active": True})


@pytest.mark.parametrize("key", ["wpa_mode", "psk_len", "ppp_pwd_set", "pass_count"])
def test_stored_playbook_with_newly_secret_named_keys_stays_readable(key):
    cap = _v2(configuration=[_step("cfg", capture=[{"key": key, "regex": "(a)"}])])
    comp = _v2(computed=[{"key": key, "expr": "1 + 1"}])
    for definition in (cap, comp):
        _out(definition)                      # old rows still read
        with pytest.raises(ValidationError):  # new saves are refused
            PlaybookDefinition.model_validate(definition)


def test_out_does_not_relax_the_pre_6_39_hints():
    with pytest.raises(ValidationError):
        _out(_v2(configuration=[_step("cfg", capture=[{"key": "api_token", "regex": "(a)"}])]))


_CLAVE = {"key": "clave", "type": "TEXT", "secret": True}


def test_filter_on_declared_secret_is_refused():
    _err(_v2(variables=[_CLAVE], configuration=[_step("cfg", template="x {{ input.clave | upper }}")]),
         "SECRET_FILTER")
    PlaybookDefinition.model_validate(
        _v2(variables=[_CLAVE], configuration=[_step("cfg", template="x {{ input.clave }}")]))
    # an undeclared variable of the same name may still be filtered
    PlaybookDefinition.model_validate(
        _v2(configuration=[_step("cfg", template="x {{ input.clave | upper }}")]))


# --- onu_web (doc 77): request.action and request.hosts are required ---

@pytest.mark.parametrize("request_", [
    None,
    {"hosts": ["10.0.0.1"]},
    {"action": "factory_reset", "hosts": ["10.0.0.1"]},
    {"action": "status"},
    {"action": "status", "hosts": []},
    {"action": "status", "hosts": "10.0.0.1"},
    {"action": "status", "hosts": ["10.0.0.1", ""]},
    {"action": "status", "hosts": ["  "]},
    {"action": "status", "hosts": [10]},
    {"action": "status", "hosts": [None]},
    {"action": "migrate", "hosts": ["10.0.0.1"]},
    {"action": "restore_backup", "hosts": ["10.0.0.1"]},
    {"action": "backup", "hosts": ["10.0.0.1"]},
    {"action": "enable_acs", "hosts": ["10.0.0.1"]},
    {"action": "wan_pppoe_v3", "hosts": ["10.0.0.1"]},
    {"action": "migrate", "hosts": ["10.0.0.1"], "expect_serial": " "},
    {"action": "migrate", "hosts": ["10.0.0.1"], "expect_serial": 123},
    {"action": "status", "hosts": ["10.0.0.1"], "reboot_if_wifi_empty": True},
])
def test_onu_web_step_needs_an_action_and_hosts(request_):
    step = {"name": "w", "driver": "onu_web", "template": "x"}
    if request_ is not None:
        step["request"] = request_
    _err({"configuration": [step]}, "onu_web")


@pytest.mark.parametrize("action", ["status", "migrate", "restore_backup", "backup", "enable_acs", "wan_pppoe_v3"])
def test_onu_web_step_accepts_each_action(action):
    d = PlaybookDefinition.model_validate({"configuration": [
        {"name": "w", "driver": "onu_web", "request": {
            "action": action, "hosts": ["10.0.0.1", "{{device.ip}}"],
            "expect_serial": "{{cpe.serial}}"}}]})
    assert d.configuration[0].request["action"] == action


@pytest.mark.parametrize("request_", [
    {"action": "status", "hosts": ["10.0.0.1"]},
    {"action": "status", "hosts": ["10.0.0.1"], "reboot_if_wifi_empty": False},
])
def test_onu_web_plain_status_needs_no_expect_serial(request_):
    PlaybookDefinition.model_validate({"configuration": [
        {"name": "w", "driver": "onu_web", "request": request_}]})
