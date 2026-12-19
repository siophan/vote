"""OPC fixes from the third 12-16 review: nobody earns on their own purchases, bind conflicts,
orders placed before binding, month validation for tier settlement, inactive channel centres."""

from datetime import timedelta
from decimal import Decimal

import pytest

from app import jobs
from app.models import PromotionSource, CommissionLedger, MonthlyTier, Order, Product, UserAttribution, utcnow
from app.services.opc import month_str, prev_month_str, promoter_month_gmv, record_order_commission
from tests.conftest import ADMIN, login

API = "/api/v1"
REFUSED = "专属码无效或不可绑定"


def _uid(client, h):
    return client.get(API + "/me", headers=h).json()["id"]


def _paid_order(db, user_id, created_at=None, yuan=1000):
    prod = db.query(Product).first()
    prod.cost_cents = 0
    prod.shipping_cost_cents = 0
    o = Order(user_id=user_id, product_id=prod.id, quantity=1, unit_price=0, total_price=0,
              status="pending_shipment", cash_total=yuan * 100, pay_amount=yuan * 100,
              created_at=created_at or utcnow())
    db.add(o)
    db.flush()
    return o


def _promoter(client, **body):
    r = client.post(API + "/admin/opc/promoters", json=body, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def _attribute(db, user_id, promoter_id):
    """An attribution that predates the safeguards (e.g. bound before the account was linked)."""
    now = utcnow()
    db.add(UserAttribution(user_id=user_id, owner_promoter_id=promoter_id, first_order_at=now - timedelta(days=1),
                           valid_until=now + timedelta(days=300), last_activity_at=now - timedelta(days=1)))
    db.flush()


# ── Fix 1: no commission on one's own purchases ───────────────────────────────

def test_channel_operator_cannot_bind_to_a_manager_under_his_own_centre(client, db):
    hx, hy = login(client, "chan_owner"), login(client, "mgr_owner")
    x, y = _uid(client, hx), _uid(client, hy)
    c = _promoter(client, name="渠道C", type="CHANNEL_CENTER", user_id=x, invite_code="CHNSELF1")
    _promoter(client, name="主理人Q", type="OPC_MANAGER", user_id=y, channel_center_id=c["id"], invite_code="OPCSUB01")
    _promoter(client, name="主理人P", type="OPC_MANAGER", invite_code="OPCFREE1")
    for code in ("CHNSELF1", "OPCSUB01"):
        r = client.post(API + "/opc/bind", json={"invite_code": code}, headers=hx)
        assert r.status_code == 400 and r.json()["detail"] == REFUSED
    assert db.get(UserAttribution, x) is None
    # a manager not under his centre is fine
    assert client.post(API + "/opc/bind", json={"invite_code": "OPCFREE1"}, headers=hx).status_code == 200


def test_channel_operator_earns_nothing_on_own_purchase_via_subordinate_manager(client, db):
    hx, hy = login(client, "chan_owner2"), login(client, "mgr_owner2")
    x, y = _uid(client, hx), _uid(client, hy)
    c = _promoter(client, name="渠道C", type="CHANNEL_CENTER", user_id=x, invite_code="CHNSELF2")
    p = _promoter(client, name="主理人P", type="OPC_MANAGER", user_id=y, channel_center_id=c["id"],
                  invite_code="OPCSUB02")
    _attribute(db, x, p["id"])
    led = record_order_commission(db, _paid_order(db, x))
    db.commit()
    # the manager (not the buyer) keeps his share; the centre's share goes to the platform pending allocation
    assert led.source_type == "MANAGER" and led.status == "settled"
    assert led.manager_id == p["id"] and led.manager_amt == Decimal("300.00")
    assert led.channel_id is None and led.channel_amt == Decimal("250.00")
    assert led.channel_account_label == "平台待分配"
    dash = client.get(API + "/me/opc", headers=hx).json()
    assert dash["channel_center"]["settled_commission"] == "0.00"


def test_manager_earns_nothing_on_own_purchase(client, db):
    hx, hy = login(client, "chan_owner3"), login(client, "mgr_owner3")
    x, y = _uid(client, hx), _uid(client, hy)
    c = _promoter(client, name="渠道C", type="CHANNEL_CENTER", user_id=x, invite_code="CHNSELF3")
    p = _promoter(client, name="主理人P", type="OPC_MANAGER", user_id=y, channel_center_id=c["id"],
                  invite_code="OPCSUB03")
    _attribute(db, y, p["id"])
    led = record_order_commission(db, _paid_order(db, y))
    zero = _paid_order(db, y, yuan=0)  # a zero-profit order has no ledger; GMV must skip it too
    zero.cash_total = 100
    db.commit()
    assert led.source_type == "CHANNEL_SELF" and led.manager_id is None and led.manager_amt == Decimal("0.00")
    assert led.channel_id is None and led.channel_account_label == "平台待分配"
    assert promoter_month_gmv(db, p["id"], month_str(utcnow())) == Decimal("0.00")
    assert client.get(API + "/me/opc", headers=hy).json()["manager"]["settled_commission"] == "0.00"
    assert client.get(API + "/me/opc", headers=hx).json()["channel_center"]["settled_commission"] == "0.00"


def test_channel_operator_earns_nothing_on_own_purchase_bound_directly(client, db):
    hx = login(client, "chan_owner4")
    x = _uid(client, hx)
    c = _promoter(client, name="渠道C", type="CHANNEL_CENTER", user_id=x, invite_code="CHNSELF4")
    _attribute(db, x, c["id"])
    led = record_order_commission(db, _paid_order(db, x))
    assert led.source_type == "CHANNEL_SELF" and led.channel_id is None


# ── Fix 2: linking an account clears the attribution it bound before ─────────

def test_linking_manager_account_clears_own_attribution(client, db):
    hx = login(client, "promoter_person")
    x = _uid(client, hx)
    p = _promoter(client, name="主理人", type="OPC_MANAGER", invite_code="OPCLATE1")
    assert client.post(API + "/opc/bind", json={"invite_code": "OPCLATE1"}, headers=hx).status_code == 200
    r = client.patch(API + f"/admin/opc/promoters/{p['id']}", json={"user_id": x}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["attributed_users"] == 0
    db.expire_all()
    assert db.get(UserAttribution, x) is None
    led = record_order_commission(db, _paid_order(db, x))
    db.commit()
    assert led.manager_id is None and led.manager_amt == Decimal("0.00")
    assert client.get(API + "/me/opc", headers=hx).json()["manager"]["settled_commission"] == "0.00"


def test_linking_centre_account_clears_attribution_to_its_managers_only(client, db):
    hx, hz = login(client, "centre_person"), login(client, "centre_person_other")
    x, z = _uid(client, hx), _uid(client, hz)
    c = _promoter(client, name="渠道C", type="CHANNEL_CENTER", invite_code="CHNLATE1")
    _promoter(client, name="主理人P", type="OPC_MANAGER", channel_center_id=c["id"], invite_code="OPCLATE3")
    _promoter(client, name="主理人Q", type="OPC_MANAGER", invite_code="OPCLATE4")
    assert client.post(API + "/opc/bind", json={"invite_code": "OPCLATE3"}, headers=hx).status_code == 200
    assert client.post(API + "/opc/bind", json={"invite_code": "OPCLATE4"}, headers=hz).status_code == 200
    assert client.patch(API + f"/admin/opc/promoters/{c['id']}", json={"user_id": x}, headers=ADMIN).status_code == 200
    db.expire_all()
    assert db.get(UserAttribution, x) is None
    # z is bound to a manager outside this centre: untouched; linking z to the centre later
    # leaves that attribution alone as well
    assert client.patch(API + f"/admin/opc/promoters/{c['id']}", json={"user_id": z}, headers=ADMIN).status_code == 200
    db.expire_all()
    assert db.get(PromotionSource, x) is None
    assert db.get(PromotionSource, z) is not None


# ── Fix 3: binding while bound to another promoter is an error ───────────────

def test_bind_while_bound_to_another_promoter_is_refused(client, db):
    h = login(client, "buyer1")
    a = _promoter(client, name="A", type="OPC_MANAGER", invite_code="OPCAAAA1")
    _promoter(client, name="B", type="OPC_MANAGER", invite_code="OPCBBBB1")
    r = client.post(API + "/opc/bind", json={"invite_code": "OPCAAAA1"}, headers=h)
    assert r.status_code == 200 and r.json()["bound"] is False and r.json()["state"] == "pending"
    r = client.post(API + "/opc/bind", json={"invite_code": "OPCBBBB1"}, headers=h)
    assert r.status_code == 409
    assert "不能重复绑定" in r.json()["detail"]
    assert db.get(PromotionSource, _uid(client, h)).promoter_id == a["id"]
    # the same code again stays a success
    r = client.post(API + "/opc/bind", json={"invite_code": " OPCAAAA1 "}, headers=h)
    assert r.status_code == 200 and r.json()["owner_promoter_id"] == a["id"]


# ── Fix 4: an order placed before binding is not attributed ──────────────────

def test_order_created_before_binding_is_not_attributed(client, db):
    h = login(client, "buyer2")
    u = _uid(client, h)
    p = _promoter(client, name="P", type="OPC_MANAGER", invite_code="OPCLATE2")
    o = _paid_order(db, u, created_at=utcnow() - timedelta(minutes=10))  # placed, not yet paid
    db.commit()
    assert client.post(API + "/opc/bind", json={"invite_code": "OPCLATE2"}, headers=h).status_code == 200
    led = record_order_commission(db, o)  # what mark_paid does
    assert led.source_type == "CHANNEL_SELF" and led.manager_id is None and led.manager_amt == Decimal("0.00")
    assert promoter_month_gmv(db, p["id"], month_str(o.created_at)) == Decimal("0.00")
    from app.services.promotion import snapshot, activate_payment
    newer = _paid_order(db, u)
    snapshot(db, newer)
    activate_payment(db, newer)
    later = record_order_commission(db, newer)
    assert later.manager_id == p["id"]


# ── Fix 5: only a finished month can be settled ──────────────────────────────

@pytest.mark.parametrize("month", ["2026-13", "2026-00", "2026-1", "abc"])
def test_settle_endpoint_rejects_malformed_month(client, month):
    r = client.post(API + "/admin/opc/settle-monthly-tiers", json={"stat_month": month}, headers=ADMIN)
    assert r.status_code == 400 and "YYYY-MM" in r.json()["detail"]


def test_settle_endpoint_rejects_current_and_future_month(client, db):
    p = _promoter(client, name="P", type="OPC_MANAGER", invite_code="OPCCUR01")
    cur = month_str(utcnow())
    nxt = month_str(utcnow() + timedelta(days=40))
    for month in (cur, nxt, "2999-01"):
        r = client.post(API + "/admin/opc/settle-monthly-tiers", json={"stat_month": month}, headers=ADMIN)
        assert r.status_code == 400 and "尚未结束" in r.json()["detail"], r.text
    db.expire_all()
    assert db.get(MonthlyTier, (p["id"], cur)) is None
    prev = prev_month_str(utcnow())
    r = client.post(API + "/admin/opc/settle-monthly-tiers", json={"stat_month": prev}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["count"] >= 1
    r = client.post(API + "/admin/opc/settle-monthly-tiers", json={}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["items"][0]["stat_month"] == prev


def test_settle_job_rejects_current_month(db, session_factory, capsys, monkeypatch):
    monkeypatch.setattr(jobs, "SessionLocal", session_factory)
    with pytest.raises(SystemExit) as exc:
        jobs.main(["settle-monthly-tiers", "--month", month_str(utcnow())])
    assert exc.value.code != 0
    assert "尚未结束" in capsys.readouterr().err
    assert jobs.main(["settle-monthly-tiers", "--month", prev_month_str(utcnow())]) == 0


# ── Fix 6: an inactive channel centre earns nothing through its managers ─────

def test_inactive_channel_centre_not_credited_through_its_managers(client, db):
    h1, h2 = login(client, "direct_buyer"), login(client, "via_mgr_buyer")
    u1, u2 = _uid(client, h1), _uid(client, h2)
    c = _promoter(client, name="C", type="CHANNEL_CENTER", invite_code="CHNOFF01")
    p = _promoter(client, name="P", type="OPC_MANAGER", channel_center_id=c["id"], invite_code="OPCOFF01")
    assert client.post(API + "/opc/bind", json={"invite_code": "CHNOFF01"}, headers=h1).status_code == 200
    assert client.post(API + "/opc/bind", json={"invite_code": "OPCOFF01"}, headers=h2).status_code == 200
    assert client.patch(API + f"/admin/opc/promoters/{c['id']}", json={"status": "INACTIVE"},
                        headers=ADMIN).status_code == 200
    db.expire_all()
    l1 = record_order_commission(db, _paid_order(db, u1))
    from app.services.promotion import snapshot, activate_payment
    order = _paid_order(db, u2)
    snapshot(db, order)
    activate_payment(db, order)
    l2 = record_order_commission(db, order)
    assert l1.channel_id is None
    assert l2.manager_id == p["id"] and l2.manager_amt == Decimal("300.00") and l2.status == "settled"
    assert l2.channel_id is None and l2.channel_account_label == "平台待分配"
    assert db.query(CommissionLedger).filter_by(channel_id=c["id"]).count() == 0
