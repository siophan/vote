"""Fixes from the sixth 12-18 review (docs/bugs.md items 13, 14 and 16)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models import AdminAudit, PromotionSource, UserAttribution, utcnow
from app.services.invitations import deleted_openid_prefix
from app.services.opc import bind_user_attribution
from tests.conftest import ADMIN, login
from tests.test_opc_third_review import _promoter, _uid

API = "/api/v1"


# ---------- 13. binding an attribution never fails on a concurrent insert ----------


def test_concurrent_bind_same_user(client, db):
    if db.bind.dialect.name != "postgresql":
        pytest.skip("requires PostgreSQL concurrency")
    h = login(client, "racer")
    a = _promoter(client, name="A", type="OPC_MANAGER", invite_code="OPCRACE1")
    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(lambda _: client.post(API + "/opc/bind", json={"invite_code": "OPCRACE1"},
                                                   headers=h).status_code, range(4)))
    assert codes == [200] * 4
    assert db.get(PromotionSource, _uid(client, h)).promoter_id == a["id"]


def test_bind_keeps_valid_and_replaces_expired_attribution(client, db):
    h = login(client, "binder")
    uid = _uid(client, h)
    a = _promoter(client, name="A", type="OPC_MANAGER", invite_code="OPCKEEP1")
    b = _promoter(client, name="B", type="OPC_MANAGER", invite_code="OPCKEEP2")
    assert bind_user_attribution(db, uid, "OPCKEEP1").owner_promoter_id == a["id"]
    assert bind_user_attribution(db, uid, "OPCKEEP2").owner_promoter_id == a["id"]  # still valid: kept
    row = db.get(UserAttribution, uid)
    row.valid_until = utcnow() - timedelta(days=1)
    db.flush()
    rebound = bind_user_attribution(db, uid, "OPCKEEP2")
    assert rebound.owner_promoter_id == b["id"] and rebound.valid_until > utcnow() + timedelta(days=300)


# ---------- 14. failed and refused operator writes are audited ----------


def _audits(db, prefix):
    db.expire_all()
    return [a.resource for a in db.scalars(select(AdminAudit).where(AdminAudit.resource.startswith(prefix)))]


def test_failed_admin_write_is_audited_with_status(client, db):
    r = client.post(API + "/admin/users/999999/flowers", json={"delta": 5, "note": "x"}, headers=ADMIN)
    assert r.status_code == 404
    assert _audits(db, "users/999999/flowers") == ["users/999999/flowers [404]"]


def test_refused_admin_write_is_audited(client, db):
    r = client.post(API + "/admin/accounts", headers=ADMIN, json={
        "username": "editor1", "password": "editor-pass-1", "display_name": "编辑", "role": "editor"})
    assert r.status_code == 201, r.text
    token = client.post(API + "/admin/auth/login", json={"username": "editor1", "password": "editor-pass-1"}).json()["token"]
    r = client.post(API + "/admin/accounts", headers={"Authorization": "Bearer " + token}, json={
        "username": "sneaky", "password": "sneaky-pass-1", "display_name": "x", "role": "admin"})
    assert r.status_code == 403
    assert "accounts [403]" in _audits(db, "accounts")


def test_successful_admin_write_is_audited_once(client, db):
    h = login(client, "audited")
    uid = _uid(client, h)
    r = client.post(API + f"/admin/users/{uid}/flowers", json={"delta": 7, "note": "x"}, headers=ADMIN)
    assert r.status_code == 200
    assert _audits(db, f"users/{uid}/flowers") == [f"users/{uid}/flowers +7"]


def test_reads_are_not_audited(client, db):
    assert client.get(API + "/admin/users", headers=ADMIN).status_code == 200
    assert _audits(db, "users") == []


# ---------- 16. the deleted-account hash has its own key ----------


def test_deleted_id_key_survives_jwt_rotation(monkeypatch):
    s = get_settings()
    legacy = deleted_openid_prefix("oWx123")  # DELETED_ID_KEY empty: keyed by JWT_SECRET, as before
    monkeypatch.setattr(s, "DELETED_ID_KEY", s.JWT_SECRET)  # what production sets before rotating
    assert deleted_openid_prefix("oWx123") == legacy
    monkeypatch.setattr(s, "JWT_SECRET", "rotated-" + "x" * 40)
    assert deleted_openid_prefix("oWx123") == legacy


def test_short_deleted_id_key_refused():
    from app.config import Settings
    with pytest.raises(ValueError):
        Settings(DELETED_ID_KEY="too-short")
