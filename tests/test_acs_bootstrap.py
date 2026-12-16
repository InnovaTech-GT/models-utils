"""acs.* bootstrap values (doc 42 §9.7): create_run checks and registration ensure."""
import base64
import json
import os
import uuid

import pytest
import sqlalchemy as sa
from conftest import CO_B

from database_utils.models.isp import (
    PURPOSE_ACTIVATION,
    AcsDeviceRegistration,
    DeviceCredential,
    ProvisioningJob,
    ProvisioningSettings,
)
from database_utils.utils import acs_bootstrap, crypto
from database_utils.utils.acs_bootstrap import acs_values, reads_acs
from database_utils.utils.provisioning_resolution import ResolutionError
from database_utils.utils.provisioning_runs import create_run, preflight_run

OLT_ACS = {"configuration": [{
    "name": "set-acs", "driver": "telnet",
    "template": "set remote_manage_cfg acs_url {{acs.url}} acl_pswd {{ acs.inform_password }} "
                "user {{acs.cr_username}} pswd {{acs.cr_password}}"}]}


@pytest.fixture()
def keks(monkeypatch):
    monkeypatch.setenv("CREDENTIALS_KEKS", json.dumps({"k1": base64.b64encode(os.urandom(32)).decode()}))
    monkeypatch.setenv("CREDENTIALS_ACTIVE_KEK_ID", "k1")
    monkeypatch.setenv("GENIEACS_CWMP_PUBLIC_URL", "https://acs.example.com/")


def _inform_credential(db, company_id, secret="Inf0rm_pw-xyz"):
    cred = DeviceCredential(id=uuid.uuid4(), company_id=company_id, name="cwmp",
                            kind="HTTP_BASIC", username=f"t-{company_id}")
    cred.secret_ciphertext, cred.dek_wrapped, cred.kek_id = crypto.encrypt_secret(
        secret, company_id, cred.id)
    db.add(cred)
    db.add(ProvisioningSettings(id=uuid.uuid4(), company_id=company_id, cwmp_credential_id=cred.id))
    db.flush()
    return cred


@pytest.fixture()
def acs_plant(db, plant, keks):
    plant.playbooks["olt-activation"].definition = OLT_ACS
    _inform_credential(db, plant.company_id)
    return plant


def _registrations(db):
    return db.execute(sa.select(AcsDeviceRegistration)).scalars().all()


def test_reads_acs():
    assert reads_acs([OLT_ACS]) and not reads_acs([{"template": "{{secret.x}} acs.url"}])


def test_values_from_settings_env_and_registration(db, acs_plant):
    values = acs_values(db, acs_plant.company_id, " ont-1 ", item_id=acs_plant.cpe.id, ensure=True)
    (reg,) = _registrations(db)
    assert reg.serial_number == "ONT-1" and reg.inventory_item_id == acs_plant.cpe.id
    assert values == {"url": "https://acs.example.com/", "inform_password": "Inf0rm_pw-xyz"}
    # acs_values never mints unless asked (cr=True with ensure)
    assert reg.cwmp_cr_username is None and reg.cwmp_cr_secret_ciphertext is None
    assert not hasattr(acs_bootstrap, "mint_cr_credentials")
    assert acs_values(db, acs_plant.company_id, "ONT-1") == values


def test_acs_base_url_wins_over_env(db, acs_plant):
    db.query(ProvisioningSettings).one().acs_base_url = "http://acs.tenant.net:7547/"
    assert acs_values(db, acs_plant.company_id, "ONT-1")["url"] == "http://acs.tenant.net:7547/"


def test_without_ensure_nothing_is_written(db, acs_plant):
    values = acs_values(db, acs_plant.company_id, "ONT-1")
    assert set(values) == {"url", "inform_password"} and _registrations(db) == []


@pytest.mark.parametrize("breakage", ["no_url", "no_credential"])
def test_not_configured(db, acs_plant, monkeypatch, breakage):
    if breakage == "no_url":
        monkeypatch.delenv("GENIEACS_CWMP_PUBLIC_URL")
    else:
        db.query(ProvisioningSettings).one().cwmp_credential_id = None
    with pytest.raises(ResolutionError) as exc:
        acs_values(db, acs_plant.company_id, "ONT-1", ensure=True)
    assert exc.value.code == "ACS_NOT_CONFIGURED" and _registrations(db) == []


def test_unsafe_value(db, acs_plant, monkeypatch):
    monkeypatch.setenv("GENIEACS_CWMP_PUBLIC_URL", "https://acs.example.com/a b")
    with pytest.raises(ResolutionError) as exc:
        acs_values(db, acs_plant.company_id, "ONT-1")
    assert exc.value.code == "ACS_VALUE_UNSAFE"


@pytest.mark.parametrize("owner", [CO_B, None])
def test_serial_claimed_elsewhere(db, acs_plant, owner):
    db.add(AcsDeviceRegistration(company_id=owner, serial_number="ONT-1", oui="00AABB"))
    db.flush()
    with pytest.raises(ResolutionError) as exc:
        acs_values(db, acs_plant.company_id, "ont-1", ensure=True)
    assert exc.value.code == "ACS_SERIAL_CLAIMED"


def test_create_run_ensures_registration_before_children(db, acs_plant):
    run = create_run(db, acs_plant.service, PURPOSE_ACTIVATION)
    (reg,) = _registrations(db)
    # T3 FD-F1: OLT_ACS reads {{acs.cr_*}}, so the live run mints the stored pair
    assert reg.company_id == acs_plant.company_id and reg.cwmp_cr_secret_ciphertext is not None
    assert "Inf0rm_pw-xyz" not in json.dumps(run.frames)


def test_create_run_refuses_before_any_child(db, acs_plant, monkeypatch):
    monkeypatch.delenv("GENIEACS_CWMP_PUBLIC_URL")
    with pytest.raises(ResolutionError) as exc:
        create_run(db, acs_plant.service, PURPOSE_ACTIVATION)
    assert exc.value.code == "ACS_NOT_CONFIGURED"
    assert db.execute(sa.select(sa.func.count()).select_from(ProvisioningJob)).scalar() == 0


def test_dry_run_and_preflight_write_no_registration(db, acs_plant):
    create_run(db, acs_plant.service, PURPOSE_ACTIVATION, dry_run=True)
    from database_utils.utils.provisioning_resolution import resolve_provisioning
    preflight_run(db, acs_plant.service, resolve_provisioning(db, acs_plant.service, PURPOSE_ACTIVATION),
                  PURPOSE_ACTIVATION)
    assert _registrations(db) == []


def test_playbooks_without_acs_tokens_never_check(db, plant, monkeypatch):
    monkeypatch.delenv("GENIEACS_CWMP_PUBLIC_URL", raising=False)
    create_run(db, plant.service, PURPOSE_ACTIVATION)
    assert _registrations(db) == []


def test_preflight_raises_create_run_conflicts(db, plant, monkeypatch):
    from database_utils.utils.provisioning_resolution import resolve_provisioning
    monkeypatch.delenv("CREDENTIALS_KEKS", raising=False)
    plant.playbooks["onu-activation"].definition = {
        "secrets": [{"key": "wifi_key", "length": 12}],
        "configuration": [{"name": "s", "driver": "simulator", "template": "{{secret.wifi_key}}"}]}
    db.flush()
    resolved = resolve_provisioning(db, plant.service, PURPOSE_ACTIVATION)
    with pytest.raises(ResolutionError) as exc:
        preflight_run(db, plant.service, resolved, PURPOSE_ACTIVATION)
    assert exc.value.code == "SECRETS_KEY_UNAVAILABLE"
    preflight_run(db, plant.service, resolved, PURPOSE_ACTIVATION, dry_run=True)  # no KEK needed


# ---- doc 73 §3: registration follows management (tr069 plans without acs.*) ----

ONU_TR069 = {"configuration": [{"name": "set-cr", "driver": "tr069",
                                "request": {"op": "setParameterValues",
                                            "parameters": {"p": ["1", "xsd:string"]}}}]}


@pytest.fixture()
def tr069_plant(db, plant, monkeypatch):
    # A DHCP-option-43 tenant: no ACS URL, no inform password, no {{acs.*}}.
    monkeypatch.delenv("GENIEACS_CWMP_PUBLIC_URL", raising=False)
    plant.playbooks["onu-activation"].definition = ONU_TR069
    db.flush()
    return plant


def test_uses_tr069():
    assert acs_bootstrap.uses_tr069([ONU_TR069])
    assert acs_bootstrap.uses_tr069([{"rollback": [{"driver": "tr069"}]}])
    assert not acs_bootstrap.uses_tr069([OLT_ACS, {"configuration": [{"driver": "telnet", "template": "tr069"}]}])


def test_tr069_plan_without_acs_tokens_registers_the_cpe(db, tr069_plant):
    create_run(db, tr069_plant.service, PURPOSE_ACTIVATION)
    (reg,) = _registrations(db)
    assert reg.company_id == tr069_plant.company_id
    assert reg.serial_number == tr069_plant.cpe.serial_number.upper()
    assert reg.inventory_item_id == tr069_plant.cpe.id and reg.created_by_user_id is None


def test_tr069_plan_dry_run_and_preflight_write_nothing(db, tr069_plant):
    from database_utils.utils.provisioning_resolution import resolve_provisioning
    create_run(db, tr069_plant.service, PURPOSE_ACTIVATION, dry_run=True)
    preflight_run(db, tr069_plant.service,
                  resolve_provisioning(db, tr069_plant.service, PURPOSE_ACTIVATION), PURPOSE_ACTIVATION)
    assert _registrations(db) == []


def test_tr069_plan_refuses_a_serial_claimed_elsewhere(db, tr069_plant):
    db.add(AcsDeviceRegistration(company_id=CO_B, serial_number=tr069_plant.cpe.serial_number.upper()))
    db.flush()
    with pytest.raises(ResolutionError) as exc:
        create_run(db, tr069_plant.service, PURPOSE_ACTIVATION)
    assert exc.value.code == "ACS_SERIAL_CLAIMED"
    assert db.execute(sa.select(sa.func.count()).select_from(ProvisioningJob)).scalar() == 0


def test_tr069_plan_reuses_the_existing_registration(db, tr069_plant):
    create_run(db, tr069_plant.service, PURPOSE_ACTIVATION)
    acs_bootstrap.ensure_cpe_registration(db, tr069_plant.company_id, tr069_plant.cpe.serial_number)
    assert len(_registrations(db)) == 1


def test_ensure_cpe_registration_needs_a_serial(db, plant):
    with pytest.raises(ResolutionError) as exc:
        acs_bootstrap.ensure_cpe_registration(db, plant.company_id, "  ")
    assert exc.value.code == "ACS_NOT_CONFIGURED" and _registrations(db) == []


@pytest.mark.parametrize("owner,expected", [(CO_B, "ACS_SERIAL_CLAIMED"), (None, "ACS_SERIAL_CLAIMED"), ("own", None)])
def test_registration_conflict_is_read_only(db, plant, owner, expected):
    db.add(AcsDeviceRegistration(company_id=plant.company_id if owner == "own" else owner,
                                 serial_number="ONT-9"))
    db.flush()
    assert acs_bootstrap.registration_conflict(db, plant.company_id, " ont-9 ") == expected
    assert acs_bootstrap.registration_conflict(db, plant.company_id, "UNKNOWN") is None
    assert len(_registrations(db)) == 1


def test_connection_request_counts_as_acs_driver():
    assert acs_bootstrap.uses_tr069([{"configuration": [{"name": "cr", "driver": "connection_request"}]}])


def test_teardown_purposes_never_register(db, tr069_plant):
    tr069_plant.playbooks["onu-suspension"].definition = ONU_TR069
    db.flush()
    create_run(db, tr069_plant.service, "SUSPENSION")
    assert _registrations(db) == []


def test_preflight_raises_the_tr069_claim_before_any_write(db, tr069_plant):
    from database_utils.utils.provisioning_resolution import resolve_provisioning
    db.add(AcsDeviceRegistration(company_id=CO_B, serial_number=tr069_plant.cpe.serial_number.upper()))
    db.flush()
    resolved = resolve_provisioning(db, tr069_plant.service, PURPOSE_ACTIVATION)
    with pytest.raises(ResolutionError) as exc:
        preflight_run(db, tr069_plant.service, resolved, PURPOSE_ACTIVATION)
    assert exc.value.code == "ACS_SERIAL_CLAIMED"
    preflight_run(db, tr069_plant.service, resolved, PURPOSE_ACTIVATION, dry_run=True)  # dry: no refusal
    assert len(_registrations(db)) == 1


# --- acs-tr069-serial: the registered serial is the item's acs_serial ---

def _ensure(db, plant):
    return acs_bootstrap.ensure_cpe_registration(
        db, plant.company_id, plant.cpe.serial_number, item_id=plant.cpe.id)


def test_acs_serial_prefers_tr069_serial_and_normalizes():
    from types import SimpleNamespace as NS
    assert acs_bootstrap.acs_serial(NS(tr069_serial=" 7872c7 ", serial_number="GPON1")) == "7872C7"
    assert acs_bootstrap.acs_serial(NS(tr069_serial=None, serial_number=" gpon1")) == "GPON1"
    assert acs_bootstrap.acs_serial(NS(tr069_serial="", serial_number=None)) == ""


def test_inventory_schema_normalizes_tr069_serial():
    from database_utils.schemas.inventory import InventoryItemUpdate
    assert InventoryItemUpdate(tr069_serial=" ab12 ").tr069_serial == "AB12"
    assert InventoryItemUpdate(tr069_serial="  ").tr069_serial is None


def test_ensure_registers_the_tr069_serial(db, plant):
    plant.cpe.tr069_serial = "787264c7b2ae"
    reg = _ensure(db, plant)
    assert reg.serial_number == "787264C7B2AE" and reg.inventory_item_id == plant.cpe.id


def test_ensure_repoints_the_items_row_to_the_tr069_serial(db, plant):
    old = _ensure(db, plant)
    assert old.serial_number == "ONT-1"
    plant.cpe.tr069_serial = "787264C7B2AE"
    reg = _ensure(db, plant)
    assert reg is old and reg.serial_number == "787264C7B2AE"
    assert len(_registrations(db)) == 1


def test_ensure_adopts_a_quarantined_row_and_drops_the_stale_one(db, plant):
    stale = _ensure(db, plant)
    plant.cpe.tr069_serial = "787264C7B2AE"
    quarantined = AcsDeviceRegistration(company_id=None, serial_number="787264C7B2AE")
    db.add(quarantined)
    db.flush()
    assert acs_bootstrap.registration_conflict(
        db, plant.company_id, "x", item_id=plant.cpe.id) is None
    reg = _ensure(db, plant)
    db.flush()
    assert reg is quarantined and reg.company_id == plant.company_id
    assert reg.inventory_item_id == plant.cpe.id
    assert _registrations(db) == [quarantined] and stale not in db


def test_quarantine_without_an_item_is_still_a_claim(db, plant):
    db.add(AcsDeviceRegistration(company_id=None, serial_number="ONT-1"))
    db.flush()
    assert acs_bootstrap.registration_conflict(db, plant.company_id, "ONT-1") == "ACS_SERIAL_CLAIMED"


def test_ensure_refuses_the_tr069_serial_of_another_tenant(db, plant):
    plant.cpe.tr069_serial = "787264C7B2AE"
    db.add(AcsDeviceRegistration(company_id=CO_B, serial_number="787264C7B2AE"))
    db.flush()
    with pytest.raises(ResolutionError) as exc:
        _ensure(db, plant)
    assert exc.value.code == "ACS_SERIAL_CLAIMED"
    assert acs_bootstrap.registration_conflict(
        db, plant.company_id, "ONT-1", item_id=plant.cpe.id) == "ACS_SERIAL_CLAIMED"


def test_a_legacy_lowercase_row_matches_case_insensitively(db, plant):
    legacy = AcsDeviceRegistration(company_id=plant.company_id, serial_number="ont-1")
    db.add(legacy)
    db.flush()
    assert _ensure(db, plant) is legacy and legacy.serial_number == "ONT-1"
    assert len(_registrations(db)) == 1


def test_a_legacy_lowercase_foreign_row_still_refuses(db, plant):
    db.add(AcsDeviceRegistration(company_id=CO_B, serial_number="ont-1"))
    db.flush()
    with pytest.raises(ResolutionError):
        _ensure(db, plant)


# --------------------------------------------------------------- stored CR pair (T3)

def _reg(db):
    (reg,) = _registrations(db)
    return reg


def test_reads_acs_cr():
    assert acs_bootstrap.reads_acs_cr([OLT_ACS])
    assert not acs_bootstrap.reads_acs_cr([{"template": "{{acs.url}} {{acs.inform_password}}"}])


def test_cr_pair_minted_once_on_live_run(db, acs_plant):
    create_run(db, acs_plant.service, PURPOSE_ACTIVATION)
    reg = _reg(db)
    assert reg.cwmp_cr_username == "cr-ont-1"
    assert reg.cwmp_cr_secret_ciphertext and reg.cwmp_cr_dek_wrapped and reg.cwmp_cr_kek_id
    user, password = acs_bootstrap.cr_credentials(db, acs_plant.company_id, "ONT-1")
    assert user == "cr-ont-1" and len(password) >= 20
    assert password.encode() not in reg.cwmp_cr_secret_ciphertext


def test_cr_pair_reused_second_run(db, acs_plant):
    create_run(db, acs_plant.service, PURPOSE_ACTIVATION, idempotency_key="a")
    first = _reg(db).cwmp_cr_secret_ciphertext
    pair = acs_bootstrap.cr_credentials(db, acs_plant.company_id, "ONT-1")
    db.query(ProvisioningJob).delete()
    db.expire_all()
    from database_utils.models.isp import ProvisioningRun
    db.query(ProvisioningRun).delete()
    create_run(db, acs_plant.service, PURPOSE_ACTIVATION, idempotency_key="b")
    assert _reg(db).cwmp_cr_secret_ciphertext == first
    assert acs_bootstrap.cr_credentials(db, acs_plant.company_id, "ONT-1") == pair


def test_no_mint_on_dry_run(db, acs_plant):
    create_run(db, acs_plant.service, PURPOSE_ACTIVATION, dry_run=True)
    assert _registrations(db) == []


def test_no_mint_on_precheck(db, acs_plant):
    """The joint invariant: a PRECHECK never writes the pair, even when a registration exists."""
    acs_bootstrap.ensure_cpe_registration(db, acs_plant.company_id, "ONT-1", item_id=acs_plant.cpe.id)
    db.flush()
    run = create_run(db, acs_plant.service, PURPOSE_ACTIVATION, mode="PRECHECK")
    assert run.id and _reg(db).cwmp_cr_secret_ciphertext is None and _reg(db).cwmp_cr_username is None
    assert acs_bootstrap.cr_credentials(db, acs_plant.company_id, "ONT-1") is None


def test_no_mint_on_preflight(db, acs_plant):
    from database_utils.utils.provisioning_resolution import resolve_provisioning
    acs_bootstrap.ensure_cpe_registration(db, acs_plant.company_id, "ONT-1", item_id=acs_plant.cpe.id)
    preflight_run(db, acs_plant.service,
                  resolve_provisioning(db, acs_plant.service, PURPOSE_ACTIVATION), PURPOSE_ACTIVATION)
    assert _reg(db).cwmp_cr_secret_ciphertext is None


def test_no_mint_when_definition_has_no_acs_cr(db, acs_plant):
    acs_plant.playbooks["olt-activation"].definition = {"configuration": [{
        "name": "set-acs", "driver": "telnet", "template": "acs {{acs.url}} {{acs.inform_password}}"}]}
    db.flush()
    create_run(db, acs_plant.service, PURPOSE_ACTIVATION)
    assert _reg(db).cwmp_cr_secret_ciphertext is None


def test_unreadable_pair_refuses_not_reminted(db, acs_plant, monkeypatch):
    create_run(db, acs_plant.service, PURPOSE_ACTIVATION, idempotency_key="a")
    before = _reg(db).cwmp_cr_secret_ciphertext
    monkeypatch.setenv("CREDENTIALS_KEKS", json.dumps({"k1": base64.b64encode(os.urandom(32)).decode()}))
    for mint in (False, True):
        with pytest.raises(ResolutionError) as exc:
            acs_bootstrap.cr_credentials(db, acs_plant.company_id, "ONT-1", mint=mint)
        assert exc.value.code == "ACS_NOT_CONFIGURED" and "unreadable" in str(exc.value)
    with pytest.raises(ResolutionError):
        acs_values(db, acs_plant.company_id, "ONT-1", ensure=True, cr=True)
    assert _reg(db).cwmp_cr_secret_ciphertext == before


def test_cr_values_pass_value_safe(db, acs_plant):
    create_run(db, acs_plant.service, PURPOSE_ACTIVATION)
    values = acs_values(db, acs_plant.company_id, "ONT-1", cr=True)
    assert set(values) == {"url", "inform_password", "cr_username", "cr_password"}
    assert all(acs_bootstrap.ACS_VALUE_SAFE.fullmatch(values[k]) for k in values)
    assert "cr_username" not in acs_values(db, acs_plant.company_id, "ONT-1")


def test_cr_uses_the_normalized_serial_and_tr069_serial(db, acs_plant):
    acs_plant.cpe.tr069_serial = "  mac-9f "
    db.flush()
    create_run(db, acs_plant.service, PURPOSE_ACTIVATION)
    reg = _reg(db)
    assert reg.serial_number == "MAC-9F" and reg.cwmp_cr_username == "cr-mac-9f"
    assert acs_bootstrap.cr_credentials(db, acs_plant.company_id, "ignored", item_id=acs_plant.cpe.id)


def test_cr_other_tenant_registration_refuses(db, acs_plant):
    db.add(AcsDeviceRegistration(company_id=CO_B, serial_number="ONT-1", oui="00AABB"))
    db.flush()
    with pytest.raises(ResolutionError) as exc:
        acs_bootstrap.cr_credentials(db, acs_plant.company_id, "ont-1", mint=True)
    assert exc.value.code == "ACS_SERIAL_CLAIMED"


def test_mint_without_kek_refuses(db, acs_plant, monkeypatch):
    monkeypatch.delenv("CREDENTIALS_KEKS")
    with pytest.raises(ResolutionError) as exc:
        acs_bootstrap.cr_credentials(db, acs_plant.company_id, "ONT-1", mint=True)
    assert exc.value.code == "ACS_NOT_CONFIGURED" and "CREDENTIALS_KEKS" in str(exc.value)


def test_cr_pair_mint_reuses_pending_registration_without_autoflush(db, acs_plant):
    # Production sessions run autoflush=False: ensure then mint in one create_run
    # must not add a second unflushed row for the serial (unique violation).
    db.query(acs_bootstrap.AcsDeviceRegistration).delete()
    db.flush()
    db.autoflush = False
    try:
        create_run(db, acs_plant.service, PURPOSE_ACTIVATION)
        pending = [r for r in db.new if isinstance(r, acs_bootstrap.AcsDeviceRegistration)]
        assert len(pending) <= 1
        db.flush()
    finally:
        db.autoflush = True
    assert db.query(acs_bootstrap.AcsDeviceRegistration).count() == 1
    assert _reg(db).cwmp_cr_username == "cr-ont-1"
