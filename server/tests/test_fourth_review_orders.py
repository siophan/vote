"""Fourth 12-16 review: OPC tier settlement timing / locking, held-commission release vs refund
reversal, auto-confirm of shipped orders and the after-sale window."""
import threading
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from tests.conftest import ADMIN, TEST_DATABASE_URL, login
from tests.test_cash_refund import _order, _paid
from tests.test_cash_shop import cash_product
from tests.test_opc_third_review import _paid_order, _promoter, _uid

from app import jobs
from app.models import AppSetting, CommissionLedger, MonthlyTier, Order, Product, User, UserAttribution, utcnow
from app.services import orders as order_service
from app.services.opc import (
    BEIJING, get_effective_tier, month_str, prev_month_str, promoter_month_gmv, record_order_commission,
    reverse_order_commission, settle_monthly_tiers,
)

API = "/api/v1"
ON_PG = not TEST_DATABASE_URL.startswith("sqlite")
pg_only = pytest.mark.skipif(not ON_PG, reason="needs PostgreSQL")


def _bind_long(db, user_id, promoter_id):
    now = utcnow()
    db.add(UserAttribution(user_id=user_id, owner_promoter_id=promoter_id,
                           first_order_at=now - timedelta(days=90), valid_until=now + timedelta(days=300),
                           last_activity_at=now - timedelta(days=90)))
    db.flush()


def _prev_month_time(day=10, hour=12, minute=0):
    y, m = map(int, prev_month_str(utcnow()).split("-"))
    return datetime(y, m, day, hour, minute, tzinfo=BEIJING).astimezone(UTC)


def _last_minute_of_prev_month():
    """23:58 Beijing on the last day of last month."""
    y, m = map(int, month_str(utcnow()).split("-"))
    return datetime(y, m, 1, tzinfo=BEIJING).astimezone(UTC) - timedelta(minutes=2)


# ---------- 1. lazy settlement: an order paid before the settle job ran gets last month's tier ----------

def test_order_before_settlement_settles_last_month_first(client, db):
    u = _uid(client, login(client, "tierbuyer4"))
    p = _promoter(client, name="P", type="OPC_MANAGER", invite_code="OPC4TIER")
    idle = _promoter(client, name="Idle", type="OPC_MANAGER", invite_code="OPC4IDLE")
    _bind_long(db, u, p["id"])
    record_order_commission(db, _paid_order(db, u, created_at=_prev_month_time(), yuan=200000))
    db.commit()
    month = prev_month_str(utcnow())
    # the console / dashboard read does not write anything
    assert get_effective_tier(db, p["id"], utcnow()) == 1
    assert db.get(MonthlyTier, (p["id"], month)) is None
    # 00:01 on the 1st, before vote-opc-settle.timer: last month is settled first, for P only
    led = record_order_commission(db, _paid_order(db, u, yuan=1000))
    db.commit()
    assert led.tier_snapshot == 3 and led.manager_amt == Decimal("400.00")
    row = db.get(MonthlyTier, (p["id"], month))
    assert row.tier == 3 and row.attributed_gmv == Decimal("200000.00")
    assert db.get(MonthlyTier, (idle["id"], month)) is None
    assert db.get(AppSetting, "opc-month:" + month) is not None
    # the job later settles the others and leaves P's row as it is
    rows = settle_monthly_tiers(db)
    db.commit()
    assert {r.promoter_id: r.tier for r in rows}[p["id"]] == 3
    assert db.get(MonthlyTier, (idle["id"], month)).tier == 1
    db.expire_all()
    assert db.get(CommissionLedger, led.id).tier_snapshot == 3


def test_new_promoter_first_month_still_tier1(client, db):
    u = _uid(client, login(client, "newbuyer4"))
    p = _promoter(client, name="New", type="OPC_MANAGER", invite_code="OPC4NEW1")
    _bind_long(db, u, p["id"])
    led = record_order_commission(db, _paid_order(db, u, yuan=1000))
    db.commit()
    assert led.tier_snapshot == 1 and led.manager_amt == Decimal("300.00")
    row = db.get(MonthlyTier, (p["id"], prev_month_str(utcnow())))
    assert row.tier == 1 and row.attributed_gmv == Decimal("0.00")


# ---------- 2. GMV goes to the month the order was paid in ----------

def test_gmv_attributed_by_paid_month(client, db):
    u = _uid(client, login(client, "latebuyer4"))
    p = _promoter(client, name="P2", type="OPC_MANAGER", invite_code="OPC4LATE")
    _bind_long(db, u, p["id"])
    prev, cur = prev_month_str(utcnow()), month_str(utcnow())
    on_time = _paid_order(db, u, created_at=_prev_month_time(), yuan=60000)
    on_time.paid_at = _prev_month_time(minute=5)
    late = _paid_order(db, u, created_at=_last_minute_of_prev_month(), yuan=70000)
    late.status, late.paid_at = "pending_payment", None  # placed 23:58, unpaid at midnight
    db.commit()
    record_order_commission(db, on_time)
    db.commit()
    rows = {r.promoter_id: r for r in settle_monthly_tiers(db)}
    db.commit()
    assert rows[p["id"]].attributed_gmv == Decimal("60000.00") and rows[p["id"]].tier == 2
    # paid at 00:03 (what mark_paid does): it belongs to this month, not to the settled one
    late.status, late.paid_at = "pending_shipment", utcnow()
    led = record_order_commission(db, late)
    db.commit()
    assert led.tier_snapshot == 2  # the tier of the month before the payment month
    assert promoter_month_gmv(db, p["id"], prev) == Decimal("60000.00")
    assert promoter_month_gmv(db, p["id"], cur) == Decimal("70000.00")
    r = client.get(API + "/admin/opc/promoters", headers=ADMIN)
    item = next(i for i in r.json()["items"] if i["id"] == p["id"])
    assert item["current_month_gmv"] == "70000.00" and item["effective_tier"] == 2


def test_gmv_still_excludes_refunded_and_cancelled(client, db):
    u = _uid(client, login(client, "refbuyer4"))
    p = _promoter(client, name="P3", type="OPC_MANAGER", invite_code="OPC4REFD")
    _bind_long(db, u, p["id"])
    for status in ("refunded", "cancelled", "refunding", "completed"):
        o = _paid_order(db, u, yuan=100)
        o.paid_at = utcnow()
        record_order_commission(db, o)
        o.status = status
    db.commit()
    assert promoter_month_gmv(db, p["id"], month_str(utcnow())) == Decimal("100.00")


# ---------- 3. overlapping settle runs ----------

@pg_only
def test_overlapping_settle_runs_second_is_noop(client, session_factory):
    p = _promoter(client, name="P", type="OPC_MANAGER", invite_code="OPC4RACE")
    a, b = session_factory(), session_factory()
    errors, results = [], []
    settle_monthly_tiers(a)  # run 1 holds the settlement lock, not yet committed

    def run2():
        try:
            results.extend(r.promoter_id for r in settle_monthly_tiers(b))
            b.commit()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
            b.rollback()

    t = threading.Thread(target=run2)
    t.start()
    time.sleep(0.5)
    assert t.is_alive()  # waiting on the lock
    a.commit()
    t.join(10)
    a.close(); b.close()
    assert not errors and p["id"] in results
    with session_factory() as s:
        assert s.scalar(select(MonthlyTier).where(MonthlyTier.promoter_id == p["id"])).tier == 1


@pg_only
def test_lazy_settlement_and_timer_overlap(client, session_factory):
    with session_factory() as db:
        u = User(openid="lazy4", nickname="l", city="", district="", community="", flower_balance=0, growth_value=0)
        db.add(u); db.commit(); uid = u.id
    p = _promoter(client, name="P", type="OPC_MANAGER", invite_code="OPC4LAZY")
    a, b = session_factory(), session_factory()
    _bind_long(a, uid, p["id"])
    a.commit()
    led = record_order_commission(a, _paid_order(a, uid, yuan=1000))  # lazy settle, uncommitted
    assert led.tier_snapshot == 1
    errors = []

    def timer():
        try:
            settle_monthly_tiers(b)
            b.commit()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
            b.rollback()

    t = threading.Thread(target=timer)
    t.start()
    time.sleep(0.5)
    a.commit()
    t.join(10)
    a.close(); b.close()
    assert not errors


# ---------- 4. releasing a held commission vs a refund reversal ----------

def _held_ledger(db, status="refunding"):
    uid = db.scalar(select(User.id).limit(1))
    if uid is None:
        u = User(openid="race4", nickname="r", city="", district="", community="", flower_balance=0, growth_value=0)
        db.add(u); db.flush(); uid = u.id
    prod = db.query(Product).first()
    o = Order(user_id=uid, product_id=prod.id, quantity=1, unit_price=0, total_price=0, status=status,
              cash_total=100000, pay_amount=100000, created_at=utcnow())
    db.add(o); db.flush()
    led = CommissionLedger(order_id=o.id, net_profit=Decimal("100"), source_type="MANAGER",
                           platform_amt=Decimal("40"), risk_amt=Decimal("10"), manager_amt=Decimal("30"),
                           channel_amt=Decimal("20"), status="pending_hold", note="暂挂")
    db.add(led); db.commit()
    return led.id, o.id


def test_release_held_and_refuse_reversed(client, db):
    led_id, order_id = _held_ledger(db, "pending_shipment")
    r = client.post(f"{API}/admin/opc/ledgers/{led_id}/release", headers=ADMIN)
    assert r.status_code == 200 and r.json()["status"] == "settled"
    led2, order2 = _held_ledger(db)
    reverse_order_commission(db, db.get(Order, order2))
    db.commit()
    r = client.post(f"{API}/admin/opc/ledgers/{led2}/release", headers=ADMIN)
    assert r.status_code == 400 and "暂挂" in r.json()["detail"]


@pg_only
def test_release_does_not_overwrite_concurrent_reversal(session_factory):
    from app.routers.opc import admin_release_held_ledger
    from fastapi import HTTPException

    with session_factory() as s:
        ledger_id, order_id = _held_ledger(s)
    op = session_factory()
    real_get = op.get

    def get_then_refund_commits(model, ident, **kw):
        row = real_get(model, ident, **kw)
        if model is CommissionLedger:  # refund notify lands right after the operator's read
            with session_factory() as other:
                reverse_order_commission(other, other.get(Order, order_id))
                other.commit()
        return row

    op.get = get_then_refund_commits
    with pytest.raises(HTTPException) as exc:
        admin_release_held_ledger(ledger_id, None, op)
    op.rollback(); op.close()
    assert exc.value.status_code == 400
    with session_factory() as s:
        final = s.get(CommissionLedger, ledger_id)
        assert final.status == "reversed" and final.reversed_at is not None


# ---------- 5. auto-confirm and the after-sale window ----------

def _shipped(client, db, openid, days_ago):
    _, h, o = _paid(client, db, openid=openid, p=cash_product(db, name="测试商品-" + openid))
    assert client.post(f"{API}/admin/orders/{o['id']}/ship", headers=ADMIN, json={"logistics_type": 4}).status_code == 200
    order = db.get(Order, o["id"])
    order.shipped_at = utcnow() - timedelta(days=days_ago)
    db.commit()
    return h, o["id"]


def test_auto_confirm_job(client, db, session_factory, monkeypatch):
    monkeypatch.setattr(jobs, "SessionLocal", session_factory)
    h_old, old = _shipped(client, db, "autoc_old", 11)
    _, fresh = _shipped(client, db, "autoc_new", 9)
    assert jobs.main(["auto-confirm"]) == 0
    o = _order(db, old)
    assert o.status == "completed" and o.completed_at is not None
    assert _order(db, fresh).status == "shipped"
    assert order_service.auto_confirm_shipped(db) == 0  # idempotent
    # no longer an open order: the account can be deleted
    assert client.delete(f"{API}/me", headers=h_old).status_code == 200


def test_auto_confirm_skips_open_after_sale(client, db):
    h, oid = _shipped(client, db, "autoc_case", 12)
    case = client.post(f"{API}/orders/{oid}/after-sale", headers=h, json={"reason": "破损"})
    assert case.status_code == 200
    assert order_service.auto_confirm_shipped(db) == 0
    assert _order(db, oid).status == "shipped"
    for action in ("accept", "reject"):
        r = client.post(f"{API}/admin/orders/{oid}/after-sale", headers=ADMIN,
                        json={"case_id": case.json()["id"], "action": action, "note": "照片显示完好"})
        assert r.status_code == 200, r.text
    assert order_service.auto_confirm_shipped(db) == 1
    assert _order(db, oid).status == "completed"


def test_auto_confirm_charity_virtual_delivery(client, db):
    from tests.test_shipping_report import _charity_cash_product
    p = _charity_cash_product(db)
    _, h, o = _paid(client, db, openid="autoc_charity", p=p)
    r = client.post(f"{API}/admin/orders/{o['id']}/ship", headers=ADMIN, json={})
    assert r.status_code == 200 and r.json()["status"] == "shipped"
    db.get(Order, o["id"]).shipped_at = utcnow() - timedelta(days=10, minutes=1)
    db.commit()
    assert order_service.auto_confirm_shipped(db) == 1
    assert _order(db, o["id"]).status == "completed"


def _completed(client, db, openid, completed_days_ago, shipped_days_ago=None):
    h, oid = _shipped(client, db, openid, shipped_days_ago or (completed_days_ago or 0) + 1)
    assert client.post(f"{API}/orders/{oid}/confirm", headers=h).status_code == 200
    order = _order(db, oid)
    order.completed_at = None if completed_days_ago is None else utcnow() - timedelta(days=completed_days_ago)
    db.commit()
    return h, oid


def _apply(client, h, oid):
    return client.post(f"{API}/orders/{oid}/after-sale", headers=h, json={"reason": "质量问题"})


def test_after_sale_window(client, db):
    h, oid = _completed(client, db, "win_in", 6)
    assert _apply(client, h, oid).status_code == 200
    h, oid = _completed(client, db, "win_out", 8)
    r = _apply(client, h, oid)
    assert r.status_code == 400 and r.json()["detail"] == "已超过售后期限，如有问题请联系客服"
    # legacy completed order without completed_at: counted from shipped_at
    h, oid = _completed(client, db, "win_legacy", None, shipped_days_ago=30)
    assert _apply(client, h, oid).status_code == 400
    h, oid = _completed(client, db, "win_legacy2", None, shipped_days_ago=3)
    assert _apply(client, h, oid).status_code == 200
    # neither timestamp: nothing to measure from, allowed
    h, oid = _completed(client, db, "win_none", None)
    _order(db, oid).shipped_at = None
    db.commit()
    assert _apply(client, h, oid).status_code == 200
    # shipped (not completed) orders are not limited
    h, oid = _shipped(client, db, "win_shipped", 9)
    assert _apply(client, h, oid).status_code == 200


@pg_only
def test_concurrent_auto_confirm_runs(client, db, session_factory):
    ids = [_shipped(client, db, f"autoc_pg{i}", 15)[1] for i in range(4)]
    counts, errors = [], []

    def run():
        try:
            with session_factory() as s:
                counts.append(order_service.auto_confirm_shipped(s))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert not errors and sum(counts) == len(ids)
    assert all(_order(db, i).status == "completed" for i in ids)


def test_order_out_carries_shipped_at_for_the_after_sale_window(client, db):
    """docs/bugs.md #5: the mini program falls back to shipped_at as the server does."""
    h, oid = _completed(client, db, "win_listing", None, shipped_days_ago=30)
    listed = next(o for o in client.get(f"{API}/me/orders", headers=h).json() if o["id"] == oid)
    assert listed["completed_at"] is None and listed["shipped_at"] is not None
