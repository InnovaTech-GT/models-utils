"""HF1 (SG-01/SG-05): `visible` secrets are retired; legacy plaintext is masked."""
import copy

from database_utils.schemas.playbook import (
    PlaybookDefinition, PlaybookSecret, mask_sensitive_outputs, normalize_definition,
)


def _legacy():
    return {
        "configuration": [{"name": "s", "driver": "tr069",
                           "request": {"op": "setParameterValues",
                                       "parameters": {"p": ["{{secret.pw}}", "xsd:string"]}}}],
        "secrets": [{"key": "pw", "length": 12, "visible": True}],
        "outputs": [{"key": "wifi_password", "label": "Wi-Fi", "value": "{{secret.pw}}",
                     "audience": ["technician", "customer"], "sensitive": False}],
    }


def test_normalize_strips_visible_idempotent():
    once = normalize_definition(_legacy())
    assert "visible" not in once["secrets"][0]
    assert once["outputs"][0]["sensitive"] is True
    assert once["outputs"][0]["audience"] == ["technician"]
    assert normalize_definition(copy.deepcopy(once)) == once


def test_noop_without_visible():
    d = {"configuration": [], "secrets": [{"key": "pw", "length": 12}], "outputs": []}
    assert normalize_definition(d) == d


def test_legacy_validates_and_snapshot_clean():
    d = PlaybookDefinition.model_validate(_legacy())
    assert d.outputs[0].sensitive is True
    assert "visible" not in d.model_dump()["secrets"][0]
    assert PlaybookSecret(key="pw", visible=True).model_dump().get("visible") is None


def test_mask_nulls_legacy_plaintext_and_refs():
    outs = [{"key": k, "secret": False, "value": "x"} for k in ("cr_username", "cr_password", "wifi_password")]
    outs += [{"key": "other", "value": "x", "ref": "secret.pw"}, {"key": "ip", "value": "1.1.1.1"}]
    got = mask_sensitive_outputs(outs)
    assert [o["value"] for o in got] == [None, None, None, None, "1.1.1.1"]
