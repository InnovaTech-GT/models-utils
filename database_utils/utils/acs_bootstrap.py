"""ACS bootstrap values for playbooks: the `acs.*` namespace (doc 42 §9.7).

An OLT step can push the CPE's TR-069 management config over OMCI (doc 42c,
doc 42b `Set ONU ACS`). The four values it needs already exist, and no
playbook author may type them:

    acs.url              provisioning_settings.acs_base_url, else env
                         GENIEACS_CWMP_PUBLIC_URL (what Settings -> Red shows)
    acs.inform_password  decrypt of provisioning_settings.cwmp_credential_id
    acs.cr_username      the CPE's STORED connection-request pair (T3, FD-F1):
    acs.cr_password      `cr-<serial lower>` + token_urlsafe(20), envelope-
                         encrypted on acs_device_registration.cwmp_cr_*
                         (AAD `company_id:registration_id`). Minted ONCE, only
                         by a live `create_run` whose definitions reference
                         `acs.cr_` (`mint=True`); every later run reuses it.
                         Never minted by a dry run, a PRECHECK or a preflight,
                         and never over a ciphertext that cannot be read. The
                         worker's per-run random pair stays only as a fallback.

`create_run` checks url + inform password (and ensures the CPE's registration,
which tags the device in the ACS) before any child exists; the provisioning
worker loads them again at claim and merges them into the job's variables IN
MEMORY only, never into job.variables, frames or logs.

Doc 73 §3: a live run whose plan has any `tr069` step also ensures the CPE's
registration even when no playbook reads `acs.*` (tenants whose ONUs learn the
ACS URL out of band, e.g. DHCP option 43). The registration follows management:
it is created at run creation and released with the CPE (backend-erp
services/cpe_link.py), never at intake.

ponytail: only the CPE's own registration is ensured; bulk pre-registration
stays POST /acs/registrations/bulk.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from database_utils.models.isp import AcsDeviceRegistration, DeviceCredential, InventoryItem
from database_utils.schemas.acs_registration import _normalize_serial
from database_utils.utils import crypto
from database_utils.utils.provisioning_resolution import ResolutionError
from database_utils.utils.transport import company_provisioning_settings

ENV_CWMP_PUBLIC_URL = "GENIEACS_CWMP_PUBLIC_URL"
ACS_KEYS = ("url", "inform_password", "cr_username", "cr_password")
ACS_TOKEN = re.compile(r"\{\{\s*acs\.")
ACS_CR_TOKEN = re.compile(r"\{\{\s*acs\.cr_")
# The capture charset (doc 42 §4.3): a space or a quote would split the
# OLT command line.
ACS_VALUE_SAFE = re.compile(r"[A-Za-z0-9_.:/+-]{1,128}")

ACS_NOT_CONFIGURED = "ACS_NOT_CONFIGURED"
ACS_VALUE_UNSAFE = "ACS_VALUE_UNSAFE"
ACS_SERIAL_CLAIMED = "ACS_SERIAL_CLAIMED"


def reads_acs(definitions: Iterable[Any]) -> bool:
    """True when any of these (definition / step list) dicts holds an {{acs.*}} token."""
    return any(ACS_TOKEN.search(json.dumps(d, default=str)) for d in definitions)


def reads_acs_cr(definitions: Iterable[Any]) -> bool:
    """True when any of these definitions holds an {{acs.cr_*}} token: only
    then does a live run mint (and every run read) the stored CR pair."""
    return any(ACS_CR_TOKEN.search(json.dumps(d, default=str)) for d in definitions)


# Drivers that resolve the CPE through the ACS (tenant-tagged GenieACS device).
ACS_DRIVERS = frozenset({"tr069", "connection_request"})


def uses_tr069(definitions: Iterable[Any]) -> bool:
    """True when any step anywhere in these definitions uses an ACS driver
    (`tr069` or `connection_request`, doc 73 §3.2): the run will talk to the
    ACS, so the CPE must be registered."""
    def walk(node) -> bool:
        if isinstance(node, dict):
            return node.get("driver") in ACS_DRIVERS or any(walk(v) for v in node.values())
        if isinstance(node, list):
            return any(walk(v) for v in node)
        return False
    return any(walk(d) for d in definitions)


def acs_url(settings) -> str | None:
    """The CWMP URL a CPE must inform: the tenant row's acs_base_url when set,
    else the platform env (Backend and ProvisionWorker both carry it)."""
    url = (getattr(settings, "acs_base_url", None) or os.getenv(ENV_CWMP_PUBLIC_URL) or "").strip()
    return url or None


def _refuse(code: str, detail: str):
    raise ResolutionError(code, detail)


def _inform_password(db: Session, company_id, settings) -> str | None:
    cred_id = getattr(settings, "cwmp_credential_id", None)
    cred = db.get(DeviceCredential, cred_id) if cred_id else None
    if cred is None or cred.company_id != company_id:
        return None
    try:
        return crypto.decrypt_secret(cred.secret_ciphertext, cred.dek_wrapped,
                                     cred.kek_id, company_id, cred.id)
    except crypto.CredentialCryptoError:
        return None


def acs_serial(item) -> str:
    """The serial the device informs the ACS with: the explicit `tr069_serial`
    when recorded (MAC-based informs differ from the inventory serial), else
    the inventory serial. Normalized (stripped, uppercase); '' when neither."""
    return _normalize_serial(getattr(item, "tr069_serial", None) or item.serial_number or "")


def _item_serial(db: Session, company_id, serial: str | None, item_id) -> str:
    """The serial to register: the item's `acs_serial` when `item_id` names one
    of this tenant's items, else the caller's `serial`, normalized."""
    item = db.get(InventoryItem, item_id) if item_id is not None else None
    if item is not None and item.company_id == company_id:
        return acs_serial(item)
    return _normalize_serial(serial or "")


def _registration(db: Session, company_id, serial: str, *, item_id=None,
                  ensure: bool = False) -> AcsDeviceRegistration | None:
    """This tenant's registration of the serial (any OUI, case-insensitive),
    created when `ensure`. A row owned by another tenant, or quarantined
    (company NULL) and not adoptable, refuses: the same rule as
    POST /acs/registrations' 409.

    With `item_id` the tenant's row already linked to that item is the one
    that must carry the serial: it is repointed when the serial changed. A
    quarantine row holding the serial (company and item both NULL) is adopted
    by the item's tenant. Exactly one row ends up linked to the item. Writes
    only when `ensure`, and never flushes."""
    q = db.query(AcsDeviceRegistration)
    order = (AcsDeviceRegistration.created_at, AcsDeviceRegistration.id)
    own = None
    if item_id is not None:
        own = (q.filter(AcsDeviceRegistration.company_id == company_id,
                        AcsDeviceRegistration.inventory_item_id == item_id)
               .order_by(*order).first())
    rows = (q.filter(func.upper(AcsDeviceRegistration.serial_number) == serial)
            .order_by(*order).all())
    foreign = [r for r in rows if r.company_id != company_id]
    adopt = bool(foreign) and item_id is not None and all(
        r.company_id is None and r.inventory_item_id is None for r in rows)
    if foreign and not adopt:
        _refuse(ACS_SERIAL_CLAIMED,
                f"The CPE serial {serial} is registered in the ACS outside this company "
                "(another tenant or quarantine)")
    if rows:
        reg = rows[0]
    elif own is not None:
        reg = own  # nobody holds the new serial: repoint the item's row
    elif ensure:
        # A row added earlier in this unflushed transaction (autoflush is off),
        # e.g. ensure then mint in one create_run: reuse it, never add a twin.
        reg = next((r for r in db.new if isinstance(r, AcsDeviceRegistration)
                    and r.company_id == company_id
                    and (r.serial_number or "").upper() == serial), None)
        if reg is None:
            reg = AcsDeviceRegistration(id=uuid.uuid4(), company_id=company_id, serial_number=serial)
            db.add(reg)
    else:
        return None
    if not ensure:
        return reg
    if adopt:
        reg.company_id = company_id
    if own is not None and own is not reg:
        db.delete(own)  # stale row of the same item under its old serial
    if reg.serial_number != serial:
        reg.serial_number = serial
    if reg.inventory_item_id is None and item_id is not None:
        reg.inventory_item_id = item_id
    return reg


def registration_conflict(db: Session, company_id, serial: str | None, *,
                          item_id=None) -> str | None:
    """Read-only twin of `ensure_cpe_registration` (doc 73 §3.3): ACS_SERIAL_CLAIMED
    when another tenant or a non-adoptable quarantine row holds the serial,
    else None. Writes nothing. `item_id` swaps `serial` for the item's `acs_serial`."""
    serial = _item_serial(db, company_id, serial, item_id)
    if not serial:
        return None
    try:
        _registration(db, company_id, serial, item_id=item_id)
    except ResolutionError as e:
        if e.code == ACS_SERIAL_CLAIMED:
            return ACS_SERIAL_CLAIMED
        raise
    return None


def ensure_cpe_registration(db: Session, company_id, serial: str | None, *,
                            item_id=None) -> AcsDeviceRegistration:
    """This tenant's registration of the CPE, created when absent and linked to
    `item_id` (doc 73 §3.1). With `item_id` the registered serial is the item's
    `acs_serial` (TR-069 serial, else inventory serial) and `serial` is only a
    fallback. Idempotent. Raises ResolutionError ACS_NOT_CONFIGURED (no
    serial) or ACS_SERIAL_CLAIMED. Flushes nothing; the caller's transaction
    owns the rows."""
    serial = _item_serial(db, company_id, serial, item_id)
    if not serial:
        _refuse(ACS_NOT_CONFIGURED, "The service's CPE has no serial number to register in the ACS")
    return _registration(db, company_id, serial, item_id=item_id, ensure=True)


def cr_credentials(db: Session, company_id, serial: str | None, *, item_id=None,
                   mint: bool = False) -> tuple[str, str] | None:
    """The CPE's stored connection-request pair `(username, password)`, or
    None when this tenant has no registration of it or no pair is stored yet.
    Goes through `_registration`, so the serial is normalized (and an item's
    `tr069_serial` wins) and another tenant's row refuses ACS_SERIAL_CLAIMED.

    An unreadable ciphertext (key gone, tampered, wrong AAD) raises
    ACS_NOT_CONFIGURED and is NEVER re-minted. With `mint` and no pair stored
    it creates `cr-<serial lower>` + token_urlsafe(20), sealed with
    `crypto.encrypt_secret(.., company_id, registration.id)`, ensuring the
    registration; the caller's transaction owns the write (nothing is flushed).
    Callers must never log or persist the password."""
    serial = _item_serial(db, company_id, serial, item_id)
    if not serial:
        return None
    reg = _registration(db, company_id, serial, item_id=item_id, ensure=mint)
    if reg is None:
        return None
    if reg.cwmp_cr_username and reg.cwmp_cr_secret_ciphertext:
        try:
            password = crypto.decrypt_secret(reg.cwmp_cr_secret_ciphertext, reg.cwmp_cr_dek_wrapped,
                                             reg.cwmp_cr_kek_id, company_id, reg.id)
        except crypto.CredentialCryptoError:
            _refuse(ACS_NOT_CONFIGURED, "CR pair unreadable")
        return reg.cwmp_cr_username, password
    if not mint:
        return None
    username, password = f"cr-{serial.lower()}", secrets.token_urlsafe(20)
    if not ACS_VALUE_SAFE.fullmatch(username):
        _refuse(ACS_VALUE_UNSAFE, "acs.cr_username has characters an OLT command cannot carry")
    try:
        sealed = crypto.encrypt_secret(password, company_id, reg.id)
    except crypto.CredentialCryptoError:
        _refuse(ACS_NOT_CONFIGURED, "Cannot store the CR pair: check CREDENTIALS_KEKS")
    reg.cwmp_cr_username = username
    reg.cwmp_cr_secret_ciphertext, reg.cwmp_cr_dek_wrapped, reg.cwmp_cr_kek_id = sealed
    return username, password


def acs_values(db: Session, company_id, serial: str | None, *, item_id=None,
               ensure: bool = False, cr: bool = False) -> dict[str, str]:
    """{url, inform_password} for the CPE `serial` of `company_id`, plus
    `cr_username` / `cr_password` when `cr` and a pair is stored (`ensure`
    also mints it, once). Callers must never log or persist the result.

    ensure=True (create_run, non-dry) creates the tenant's registration of the
    serial when absent and stamps the inventory item; ensure=False
    (preflight, dry run, the worker) writes nothing.

    Raises ResolutionError ACS_NOT_CONFIGURED (no URL, no / unreadable inform
    credential, no CPE serial), ACS_SERIAL_CLAIMED, or ACS_VALUE_UNSAFE (a
    value outside [A-Za-z0-9_.:/+-]{1,128})."""
    settings = company_provisioning_settings(db, company_id)
    url = acs_url(settings)
    if url is None:
        _refuse(ACS_NOT_CONFIGURED, "No ACS URL: set GENIEACS_CWMP_PUBLIC_URL (or the tenant's ACS URL)")
    password = _inform_password(db, company_id, settings)
    if password is None:
        _refuse(ACS_NOT_CONFIGURED,
                "No readable TR-069 inform password: generate it in Configuración → Red")
    values = {"url": url, "inform_password": password}
    for key, value in values.items():
        if not ACS_VALUE_SAFE.fullmatch(value):
            _refuse(ACS_VALUE_UNSAFE, f"acs.{key} has characters an OLT command cannot carry")
    serial = _item_serial(db, company_id, serial, item_id)
    if not serial:
        _refuse(ACS_NOT_CONFIGURED, "The service's CPE has no serial number to register in the ACS")
    _registration(db, company_id, serial, item_id=item_id, ensure=ensure)
    if cr:
        pair = cr_credentials(db, company_id, serial, item_id=item_id, mint=ensure)
        if pair is not None:
            for key, value in zip(("cr_username", "cr_password"), pair):
                if not ACS_VALUE_SAFE.fullmatch(value):
                    _refuse(ACS_VALUE_UNSAFE, f"acs.{key} has characters an OLT command cannot carry")
                values[key] = value
    return values
