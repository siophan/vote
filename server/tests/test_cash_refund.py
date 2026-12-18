import logging
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app import pay
from app.config import get_settings
from app.models import FlowerLedger, Order, Payment, Product, User
from app.pay import PayError
from app.pay.mock import MockPayClient
from app.pay.wechat import WechatPayClient
from app.services.ledger import apply_delta, lock_user
from app.services.payments import on_refund_result, refund_order, retry_refund
from tests.conftest import cash_quote, ADMIN, balance, fund, login
from tests.test_cash_shop import cash_product
from tests.test_pay_notify import signed_notify
from tests.test_shop import ADDRESS
from tests.test_wechat_pay_client import APPID, MCHID, WRONG_KEY, _capture

API = "/api/v1"
REFUND_NOTIFY = f"{API}/pay/wechat/refund-notify"
NOT_RETRYABLE = "该订单不需要重试退款"
NOT_MARKABLE = "该订单不需要标记线下退款"


def _uid(client, h) -> int:
    return client.get(f"{API}/me", headers=h).json()["id"]


def _place(client, p, openid="user_a", flowers=2300):
    """A user with `flowers` and a fresh pending cash order for `p` (39.90, cap 15.00)."""
    h = login(client, openid)
    if flowers:
        fund(client, h, flowers)
    r = client.post(f"{API}/orders", headers=h, json={"product_id": p.id, "quantity": 1, "address": ADDRESS,
        "expected_quote": cash_quote(client, h, p.id)})
    assert r.status_code == 200, r.text
    return h, r.json()


def _paid(client, db, openid="user_a", p=None):
    """A paid (pending_shipment) cash order: 1500 flowers deducted, 24.90 paid, stock 9."""
    p = p or cash_product(db)
    h, o = _place(client, p, openid)
    r = client.post(f"{API}/pay/mock/{o['id']}/succeed", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "pending_shipment", r.text
    return p, h, o


def _order(db, order_id) -> Order:
    db.expire_all()
    return db.get(Order, order_id)


def _rows(db, order_id, kind) -> list[Payment]:
    db.expire_all()
    return list(db.scalars(
        select(Payment).where(Payment.order_id == order_id, Payment.kind == kind).order_by(Payment.id)
    ))


def _stock(db, product_id) -> int:
    db.expire_all()
    return db.get(Product, product_id).stock


def _ledger(db, uid) -> list[FlowerLedger]:
    db.expire_all()
    return list(db.scalars(select(FlowerLedger).where(FlowerLedger.user_id == uid).order_by(FlowerLedger.id)))


def _refunds(db, uid) -> list[FlowerLedger]:
    return [e for e in _ledger(db, uid) if e.reason == "refund"]


def _stats(client) -> dict:
    r = client.get(f"{API}/admin/stats", headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def _cancel(client, h, order_id):
    return client.post(f"{API}/orders/{order_id}/cancel", headers=h)


def _admin(client, order_id, action="refund", **body):
    path = f"{API}/admin/orders/{order_id}/{action}"
    return client.post(path, json=body or None, headers=ADMIN)


@pytest.fixture()
def refund_error(monkeypatch):
    """MockPayClient.refund fails synchronously, as for a WeChat error or a network failure."""

    def boom(self, out_trade_no, out_refund_no, amount):
        raise PayError("refund failed", 403, "NOT_ENOUGH")

    monkeypatch.setattr(MockPayClient, "refund", boom)
    return monkeypatch


@pytest.fixture()
def refund_processing(monkeypatch):
    calls = []

    def processing(self, out_trade_no, out_refund_no, amount):
        calls.append((out_trade_no, out_refund_no, amount))
        return "PROCESSING"

    monkeypatch.setattr(MockPayClient, "refund", processing)
    return calls


def test_user_cancel_paid_order_refunds(client, db):
    p, h, o = _paid(client, db)
    assert balance(client, h) == 800 and _stock(db, p.id) == 9
    r = _cancel(client, h, o["id"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "refunded" and r.json()["status_text"] == "已退款"
    order = _order(db, o["id"])
    assert order.refunded_at is not None
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10
    [refund] = _rows(db, o["id"], "refund")
    assert (refund.status, refund.amount) == ("success", 2490)
    assert refund.out_no.startswith("LHR") and len(refund.out_no) == 23
    assert refund.out_no[11:19] == f"{o['id']:08d}"
    [back] = _refunds(db, _uid(client, h))
    assert (back.delta, back.ref_type, back.ref_id) == (1500, "order", o["id"])
    # Refunded: a second cancel is rejected and changes nothing.
    assert _cancel(client, h, o["id"]).status_code == 400
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10


def test_cancel_pending_but_actually_paid_refunds(client, db):
    p = cash_product(db)
    h, o = _place(client, p)
    row = _rows(db, o["id"], "pay")[0]
    row.status = "success"  # paid on WeChat's side; the notify has not arrived yet
    db.commit()
    r = _cancel(client, h, o["id"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "refunded"
    order = _order(db, o["id"])
    assert order.paid_at is not None and order.refunded_at is not None
    assert [x.status for x in _rows(db, o["id"], "refund")] == ["success"]
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10
    assert len(_refunds(db, _uid(client, h))) == 1


def test_flower_order_cancel_unchanged(client, db):
    h = login(client)
    fund(client, h, 5000)
    o = client.post(f"{API}/orders", json={"product_id": 1, "quantity": 1, "address": ADDRESS}, headers=h).json()
    stock = _stock(db, 1)
    r = _cancel(client, h, o["id"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    assert balance(client, h) == 5000 and _stock(db, 1) == stock + 1
    assert _rows(db, o["id"], "refund") == [] and _order(db, o["id"]).refunded_at is None


def test_admin_refund_after_ship_no_restock(client, db):
    p, h, o = _paid(client, db)
    r = client.post(f"{API}/admin/orders/{o['id']}/ship", json={"express_company": "SF", "tracking_no": "SF1"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    r = _admin(client, o["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "refunded" and body["user_id"] == _uid(client, h) and "user_nickname" in body
    assert _stock(db, p.id) == 9 and balance(client, h) == 2300
    assert [x.status for x in _rows(db, o["id"], "refund")] == ["success"]


def test_admin_refund_before_ship_restocks(client, db):
    p, h, o = _paid(client, db)
    r = _admin(client, o["id"])
    assert r.status_code == 200 and r.json()["status"] == "refunded", r.text
    assert _stock(db, p.id) == 10 and balance(client, h) == 2300


def test_admin_refund_rejects_other_orders(client, db):
    p = cash_product(db)
    h, pending = _place(client, p)
    fund(client, h, 1000)
    flower = client.post(f"{API}/orders", json={"product_id": 1, "quantity": 1, "address": ADDRESS}, headers=h).json()
    for order_id in (pending["id"], flower["id"]):
        r = _admin(client, order_id)
        assert r.status_code == 400, r.text
    assert _order(db, pending["id"]).status == "pending_payment"
    assert _order(db, flower["id"]).status == "pending_shipment"
    assert _admin(client, 99999).status_code == 404
    assert client.post(f"{API}/admin/orders/{pending['id']}/refund").status_code == 401


def test_refund_payerror_then_retry(client, db, refund_error):
    p, h, o = _paid(client, db)
    r = _cancel(client, h, o["id"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "refunding" and r.json()["status_text"] == "退款中"
    [row] = _rows(db, o["id"], "refund")
    assert row.status == "failed"
    first_no = row.out_no
    # Flowers and stock went back when the refund started.
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10
    assert _stats(client)["refund_abnormal"] == 1

    # Still failing: the retry keeps the order refunding and the row failed.
    r = _admin(client, o["id"], "refund/retry")
    assert r.status_code == 200 and r.json()["status"] == "refunding", r.text
    assert [x.status for x in _rows(db, o["id"], "refund")] == ["failed"]

    refund_error.undo()
    calls = []
    real = MockPayClient.refund

    def spy(self, out_trade_no, out_refund_no, amount):
        calls.append((out_trade_no, out_refund_no, amount))
        return real(self, out_trade_no, out_refund_no, amount)

    refund_error.setattr(MockPayClient, "refund", spy)
    r = _admin(client, o["id"], "refund/retry")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "refunded"
    order = _order(db, o["id"])
    assert calls == [(order.out_trade_no, first_no, 2490)]
    [row] = _rows(db, o["id"], "refund")
    assert (row.out_no, row.status) == (first_no, "success")
    assert order.refunded_at is not None
    assert _stats(client)["refund_abnormal"] == 0
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10
    assert len(_refunds(db, _uid(client, h))) == 1


def test_mark_offline(client, db, refund_error):
    p, h, o = _paid(client, db)
    assert _cancel(client, h, o["id"]).json()["status"] == "refunding"
    assert [x.status for x in _rows(db, o["id"], "refund")] == ["failed"]
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10
    r = _admin(client, o["id"], "refund/mark-offline", note="   ")
    assert r.status_code == 400
    r = _admin(client, o["id"], "refund/mark-offline", note="x" * 201)
    assert r.status_code == 400
    r = _admin(client, o["id"], "refund/mark-offline", note="商户平台手工退款")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "refunded"
    [row] = _rows(db, o["id"], "refund")
    assert row.status == "success" and row.notify_raw == {"offline": True, "note": "商户平台手工退款"}
    assert _order(db, o["id"]).refunded_at is not None
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10
    assert len(_refunds(db, _uid(client, h))) == 1
    assert _stats(client)["refund_abnormal"] == 0
    # Already refunded: nothing to mark.
    r = _admin(client, o["id"], "refund/mark-offline", note="again")
    assert r.status_code == 400 and r.json()["detail"] == NOT_MARKABLE


def test_mark_offline_abnormal(client, db, refund_processing):
    _, h, o = _paid(client, db)
    _cancel(client, h, o["id"])
    [row] = _rows(db, o["id"], "refund")
    on_refund_result(db, row.out_no, "ABNORMAL", None, {"refund_status": "ABNORMAL"})
    r = _admin(client, o["id"], "refund/mark-offline", note="线下转账")
    assert r.status_code == 200 and r.json()["status"] == "refunded", r.text
    assert _rows(db, o["id"], "refund")[0].status == "success"


def test_mark_offline_rejected_while_refund_in_flight(client, db, refund_processing):
    p = cash_product(db)
    _, paid = _paid(client, db, "user_a", p)[1:]
    r = _admin(client, paid["id"], "refund/mark-offline", note="x")
    assert r.status_code == 400 and r.json()["detail"] == NOT_MARKABLE
    assert _order(db, paid["id"]).status == "pending_shipment"

    _, h, o = _paid(client, db, "user_b", p)
    assert _cancel(client, h, o["id"]).json()["status"] == "refunding"
    r = _admin(client, o["id"], "refund/mark-offline", note="商户平台手工退款")
    assert r.status_code == 400 and r.json()["detail"] == NOT_MARKABLE
    order = _order(db, o["id"])
    assert order.status == "refunding" and order.refunded_at is None
    [row] = _rows(db, o["id"], "refund")
    assert (row.status, row.notify_raw) == ("processing", None)
    assert balance(client, h) == 2300 and _stock(db, p.id) == 9  # user_a's order still holds one


def test_retry_rejected_when_not_failed(client, db, refund_processing):
    p = cash_product(db)
    _, paid = _paid(client, db, "user_a", p)[1:]
    r = _admin(client, paid["id"], "refund/retry")
    assert r.status_code == 400 and r.json()["detail"] == NOT_RETRYABLE

    _, h, o = _paid(client, db, "user_b", p)
    assert _cancel(client, h, o["id"]).json()["status"] == "refunding"
    assert [x.status for x in _rows(db, o["id"], "refund")] == ["processing"]
    assert _stats(client)["refund_abnormal"] == 0
    r = _admin(client, o["id"], "refund/retry")
    assert r.status_code == 400 and r.json()["detail"] == NOT_RETRYABLE
    assert len(refund_processing) == 1


def test_late_payment_after_close_auto_refunds(client, db, refund_processing):
    p = cash_product(db)
    h, o = _place(client, p)
    uid = _uid(client, h)
    assert _cancel(client, h, o["id"]).json()["status"] == "closed"
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10

    # The payment lands after the close: refund the cash only.
    r = client.post(f"{API}/pay/mock/{o['id']}/succeed", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "refunding"
    assert [x.status for x in _rows(db, o["id"], "pay")] == ["success"]
    [row] = _rows(db, o["id"], "refund")
    assert (row.status, row.amount) == ("processing", 2490)
    assert refund_processing == [(_order(db, o["id"]).out_trade_no, row.out_no, 2490)]

    on_refund_result(db, row.out_no, "SUCCESS", "wx_refund_1", {"refund_status": "SUCCESS"})
    order = _order(db, o["id"])
    assert order.status == "refunded" and order.refunded_at is not None
    [row] = _rows(db, o["id"], "refund")
    assert (row.status, row.wx_id) == ("success", "wx_refund_1")
    # A duplicate result and a duplicate payment are both no-ops.
    on_refund_result(db, row.out_no, "ABNORMAL", None, None)
    assert client.post(f"{API}/pay/mock/{o['id']}/succeed", headers=h).json()["status"] == "refunded"
    assert _rows(db, o["id"], "refund")[0].status == "success"
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10
    assert len(_refunds(db, uid)) == 1


def test_late_payment_after_close_mock_refunds_sync(client, db):
    p = cash_product(db)
    h, o = _place(client, p)
    _cancel(client, h, o["id"])
    r = client.post(f"{API}/pay/mock/{o['id']}/succeed", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "refunded", r.text
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10
    assert len(_refunds(db, _uid(client, h))) == 1


@pytest.fixture()
def wx_refund(monkeypatch):
    """A live client whose refund call answers PROCESSING, with matching mchid/appid in settings."""
    monkeypatch.setenv("WECHAT_PAY_MCHID", MCHID)
    monkeypatch.setenv("WECHAT_APPID", APPID)
    get_settings.cache_clear()
    captured, live = _capture({"status": "PROCESSING", "refund_id": "wx_r_sync"})
    monkeypatch.setattr(pay, "pay_client_for", lambda db: live)
    yield captured
    monkeypatch.undo()
    get_settings.cache_clear()


def _refund_resource(db, order_id, **over) -> dict:
    order = _order(db, order_id)
    [row] = _rows(db, order_id, "refund")
    base = {
        "mchid": MCHID,
        "out_trade_no": order.out_trade_no,
        "transaction_id": order.transaction_id,
        "out_refund_no": row.out_no,
        "refund_id": "50000000000000000000000001",
        "refund_status": "SUCCESS",
        "amount": {"total": order.pay_amount, "refund": order.pay_amount,
                   "payer_total": order.pay_amount, "payer_refund": order.pay_amount},
    }
    return {**base, **over}


def _post_refund_notify(client, resource, keys=None):
    headers, body = signed_notify(keys or {}, resource)
    return client.post(REFUND_NOTIFY, content=body, headers={**headers, "Content-Type": "application/json"})


def test_refund_notify_success_and_abnormal(client, db, wx_refund):
    p = cash_product(db)
    _, h, o = _paid(client, db, "user_a", p)
    _, h2, o2 = _paid(client, db, "user_b", p)
    for hh, oo in ((h, o), (h2, o2)):
        r = _cancel(client, hh, oo["id"])
        assert r.status_code == 200 and r.json()["status"] == "refunding", r.text
    assert [req.url.path for req in wx_refund] == ["/v3/refund/domestic/refunds"] * 2
    assert all(x.status == "processing" for oid in (o["id"], o2["id"]) for x in _rows(db, oid, "refund"))

    # Bad signature: rejected, nothing changes.
    r = _post_refund_notify(client, _refund_resource(db, o["id"]), {"key": WRONG_KEY})
    assert r.status_code == 401 and r.json() == {"code": "FAIL", "message": "签名错误"}
    assert _order(db, o["id"]).status == "refunding"

    res = _refund_resource(db, o["id"])
    assert _post_refund_notify(client, res).status_code == 204
    order = _order(db, o["id"])
    assert order.status == "refunded" and order.refunded_at is not None
    [row] = _rows(db, o["id"], "refund")
    assert (row.status, row.wx_id) == ("success", res["refund_id"])
    assert row.notify_raw["out_refund_no"] == row.out_no
    refunded_at = order.refunded_at
    assert _post_refund_notify(client, res).status_code == 204  # duplicate: idempotent
    assert _order(db, o["id"]).refunded_at == refunded_at

    assert _post_refund_notify(client, _refund_resource(db, o2["id"], refund_status="ABNORMAL")).status_code == 204
    assert _order(db, o2["id"]).status == "refunding"
    assert [x.status for x in _rows(db, o2["id"], "refund")] == ["abnormal"]
    assert _stats(client)["refund_abnormal"] == 1

    # Unknown refund number: acknowledged and ignored.
    assert _post_refund_notify(client, _refund_resource(db, o2["id"], out_refund_no="LHRNOSUCH")).status_code == 204
    assert balance(client, h) == 2300 and balance(client, h2) == 2300


def test_refund_notify_wrong_merchant(client, db, wx_refund):
    _, h, o = _paid(client, db)
    _cancel(client, h, o["id"])
    r = _post_refund_notify(client, _refund_resource(db, o["id"], mchid="someone_else"))
    assert r.status_code == 200
    assert _order(db, o["id"]).status == "refunding"
    assert [x.status for x in _rows(db, o["id"], "refund")] == ["abnormal"]


def test_refund_notify_off_mode_404(client, db, monkeypatch):
    monkeypatch.setenv("WECHAT_PAY_MODE", "off")
    get_settings.cache_clear()
    try:
        assert client.post(REFUND_NOTIFY, content=b"{}").status_code == 404
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_ledger_consistent_after_refunds(client, db):
    p, h, o = _paid(client, db)
    uid = _uid(client, h)
    # Debt that arose after paying (balance spent, then a clawback overshot).
    user = lock_user(db, uid)
    apply_delta(db, user, -800, "admin_adjust")
    user.flower_debt = 500
    db.commit()
    assert _cancel(client, h, o["id"]).json()["status"] == "refunded"

    db.expire_all()
    user = db.get(User, uid)
    rows = _ledger(db, uid)
    assert user.flower_balance == sum(e.delta for e in rows)
    repaid = -sum(e.delta for e in rows if e.reason == "debt_repay")
    assert repaid == 500 and user.flower_debt == 500 - repaid
    [back] = _refunds(db, uid)
    assert (back.delta, back.ref_type, back.ref_id) == (1500, "order", o["id"])
    assert user.flower_balance == 1000 and _stock(db, p.id) == 10


# ---------- stuck refunds (pending: WeChat never answered; processing: no notify) ----------


@pytest.fixture()
def refund_crash(monkeypatch):
    """MockPayClient.refund dies with a non-PayError, as when the process is killed mid-request."""

    def crash(self, out_trade_no, out_refund_no, amount):
        raise RuntimeError("worker killed")

    monkeypatch.setattr(MockPayClient, "refund", crash)
    return monkeypatch


def _crashed_refund(client, db, refund_crash, openid="user_a", p=None):
    """A paid order whose refund started (committed `refunding` + a `pending` row) and then crashed."""
    p, h, o = _paid(client, db, openid, p)
    with pytest.raises(RuntimeError):
        refund_order(db, o["id"])
    db.rollback()
    assert _order(db, o["id"]).status == "refunding"
    [row] = _rows(db, o["id"], "refund")
    assert row.status == "pending"
    return p, h, o


def _age_refund(db, order_id, delta: timedelta) -> None:
    """Back-date the order's refund row (its age counts from `updated_at`)."""
    db.execute(
        update(Payment).where(Payment.order_id == order_id, Payment.kind == "refund")
        .values(updated_at=datetime.now(UTC) - delta)
    )
    db.commit()


def _admin_row(client, order_id) -> dict:
    r = client.get(f"{API}/admin/orders", params={"status": "refunding"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    [row] = [x for x in r.json()["items"] if x["id"] == order_id]
    return row


def test_retry_stuck_pending_refund(client, db, refund_crash):
    p, h, o = _crashed_refund(client, db, refund_crash)
    first_no = _rows(db, o["id"], "refund")[0].out_no
    _age_refund(db, o["id"], timedelta(minutes=11))
    assert _stats(client)["refund_abnormal"] == 1
    row = _admin_row(client, o["id"])
    assert (row["refund_retryable"], row["refund_offline_allowed"]) == (True, False)

    # A retry that crashes again restarts the 10-minute clock.
    with pytest.raises(RuntimeError):
        retry_refund(db, o["id"])
    db.rollback()
    assert [x.status for x in _rows(db, o["id"], "refund")] == ["pending"]
    assert _stats(client)["refund_abnormal"] == 0
    assert _admin_row(client, o["id"])["refund_retryable"] is False

    _age_refund(db, o["id"], timedelta(minutes=11))
    refund_crash.undo()
    calls = []
    real = MockPayClient.refund

    def spy(self, out_trade_no, out_refund_no, amount):
        calls.append(out_refund_no)
        return real(self, out_trade_no, out_refund_no, amount)

    refund_crash.setattr(MockPayClient, "refund", spy)
    r = _admin(client, o["id"], "refund/retry")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "refunded"
    assert (body["refund_retryable"], body["refund_offline_allowed"]) == (False, False)
    assert calls == [first_no]
    [row] = _rows(db, o["id"], "refund")
    assert (row.out_no, row.status) == (first_no, "success")
    assert _stats(client)["refund_abnormal"] == 0
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10
    assert len(_refunds(db, _uid(client, h))) == 1


def test_retry_rejected_recent_pending(client, db, refund_crash):
    _, _, o = _crashed_refund(client, db, refund_crash)
    _age_refund(db, o["id"], timedelta(minutes=9))
    assert _stats(client)["refund_abnormal"] == 0
    assert _admin_row(client, o["id"])["refund_retryable"] is False
    r = _admin(client, o["id"], "refund/retry")
    assert r.status_code == 400 and r.json()["detail"] == NOT_RETRYABLE
    assert [x.status for x in _rows(db, o["id"], "refund")] == ["pending"]


def test_mark_offline_rejected_on_stuck_pending(client, db, refund_crash):
    _, _, o = _crashed_refund(client, db, refund_crash)
    _age_refund(db, o["id"], timedelta(minutes=11))
    r = _admin(client, o["id"], "refund/mark-offline", note="商户平台手工退款")
    assert r.status_code == 400 and r.json()["detail"] == NOT_MARKABLE
    order = _order(db, o["id"])
    assert order.status == "refunding" and order.refunded_at is None
    [row] = _rows(db, o["id"], "refund")
    assert (row.status, row.notify_raw) == ("pending", None)


def test_processing_not_stuck_until_72h(client, db, refund_processing):
    _, h, o = _paid(client, db)
    assert _cancel(client, h, o["id"]).json()["status"] == "refunding"
    [row] = _rows(db, o["id"], "refund")
    assert row.status == "processing"
    assert _stats(client)["refund_abnormal"] == 0
    assert _admin_row(client, o["id"])["refund_retryable"] is False
    assert _admin(client, o["id"], "refund/retry").status_code == 400

    _age_refund(db, o["id"], timedelta(hours=71))
    assert _stats(client)["refund_abnormal"] == 0
    assert _admin(client, o["id"], "refund/retry").status_code == 400

    _age_refund(db, o["id"], timedelta(hours=73))
    assert _stats(client)["refund_abnormal"] == 1
    flags = _admin_row(client, o["id"])
    assert (flags["refund_retryable"], flags["refund_offline_allowed"]) == (True, False)
    r = _admin(client, o["id"], "refund/mark-offline", note="x")
    assert r.status_code == 400 and r.json()["detail"] == NOT_MARKABLE
    r = _admin(client, o["id"], "refund/retry")
    assert r.status_code == 200 and r.json()["status"] == "refunding", r.text
    # WeChat accepted it again: the same refund number, back on the 72-hour clock.
    assert [c[1] for c in refund_processing] == [row.out_no, row.out_no]
    assert [x.status for x in _rows(db, o["id"], "refund")] == ["processing"]
    assert _stats(client)["refund_abnormal"] == 0


def test_failed_refund_flags(client, db, refund_error):
    _, h, o = _paid(client, db)
    _cancel(client, h, o["id"])
    flags = _admin_row(client, o["id"])
    assert (flags["refund_retryable"], flags["refund_offline_allowed"]) == (True, True)
    r = _admin(client, o["id"], "refund/retry")
    assert r.status_code == 200
    assert (r.json()["refund_retryable"], r.json()["refund_offline_allowed"]) == (True, True)


def test_refund_success_notify_after_mark_offline_is_flagged(client, db, wx_refund, monkeypatch, caplog):
    def timeout(self, out_trade_no, out_refund_no, amount):
        raise PayError("refund: network error: ReadTimeout")  # WeChat may have accepted it

    monkeypatch.setattr(WechatPayClient, "refund", timeout)
    _, h, o = _paid(client, db)
    assert _cancel(client, h, o["id"]).json()["status"] == "refunding"
    assert [x.status for x in _rows(db, o["id"], "refund")] == ["failed"]
    r = _admin(client, o["id"], "refund/mark-offline", note="商户平台手工退款")
    assert r.status_code == 200 and r.json()["status"] == "refunded", r.text

    res = _refund_resource(db, o["id"])
    with caplog.at_level(logging.ERROR, logger="app.services.payments"):
        assert _post_refund_notify(client, res).status_code == 204
    assert any(rec.levelno == logging.ERROR and "possible double refund" in rec.getMessage()
               for rec in caplog.records)
    order = _order(db, o["id"])
    assert order.status == "refunded"
    [row] = _rows(db, o["id"], "refund")
    assert row.status == "success" and row.wx_id == res["refund_id"]
    assert row.notify_raw["offline"] is True and row.notify_raw["note"] == "商户平台手工退款"
    assert row.notify_raw["wechat_after_offline"]["out_refund_no"] == row.out_no
    r = client.get(f"{API}/admin/orders", params={"status": "refunded"}, headers=ADMIN)
    [pay_row] = [p for p in r.json()["items"][0]["payments"] if p["kind"] == "refund"]
    assert pay_row["wechat_after_offline"] is True
    assert balance(client, h) == 2300 and len(_refunds(db, _uid(client, h))) == 1
