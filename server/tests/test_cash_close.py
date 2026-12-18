import logging
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app import jobs, pay
from app.models import FlowerLedger, Order, Payment, Product, User
from app.pay import PayError, TradeState
from app.services.ledger import apply_delta, lock_user
from app.services.payments import close_expired
from tests.conftest import cash_quote, ADMIN, balance, fund, login
from tests.test_cash_shop import cash_product, off_mode  # noqa: F401  (fixture)
from tests.test_shop import ADDRESS

API = "/api/v1"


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


def _placed(client, db, flowers=2300):
    p = cash_product(db)
    h, o = _place(client, p, flowers=flowers)
    return p, h, o


def _expire(db, order_id):
    order = db.get(Order, order_id)
    order.expire_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()


def _order(db, order_id) -> Order:
    db.expire_all()
    return db.get(Order, order_id)


def _pay_row(db, order_id) -> Payment:
    db.expire_all()
    return db.scalars(select(Payment).where(Payment.order_id == order_id, Payment.kind == "pay")).one()


def _stock(db, product_id) -> int:
    db.expire_all()
    return db.get(Product, product_id).stock


def _ledger(db, uid) -> list[FlowerLedger]:
    db.expire_all()
    return list(db.scalars(select(FlowerLedger).where(FlowerLedger.user_id == uid).order_by(FlowerLedger.id)))


def _assert_untouched(client, db, p, h, o):
    order = _order(db, o["id"])
    assert order.status == "pending_payment" and order.closed_at is None
    assert balance(client, h) == 800 and _stock(db, p.id) == 9
    assert _pay_row(db, o["id"]).status == "pending"
    assert [e.reason for e in _ledger(db, _uid(client, h))] == ["admin_adjust", "cash_deduct"]


class FakePay:
    """Stands in for `pay.pay_client_for(db)`; records the calls it gets."""

    def __init__(self, states=None, default="NOTPAY", query_error=False, close_error=False, refund_error=False):
        self.states = states or {}  # out_trade_no -> TradeState
        self.default = default
        self.query_error = query_error
        self.close_error = close_error
        self.refund_error = refund_error
        self.calls: list[tuple] = []

    def refund(self, out_trade_no: str, out_refund_no: str, amount: int) -> str:
        self.calls.append(("refund", out_trade_no, amount))
        if self.refund_error:
            raise PayError("refund failed", 403, "NOT_ENOUGH")
        return "SUCCESS"

    def query(self, out_trade_no: str) -> TradeState:
        self.calls.append(("query", out_trade_no))
        if self.query_error:
            raise PayError("query failed", 500, "SYSTEM_ERROR")
        return self.states.get(out_trade_no, TradeState(self.default, None, None))

    def close(self, out_trade_no: str) -> None:
        self.calls.append(("close", out_trade_no))
        if self.close_error:
            raise PayError("close failed", 500, "SYSTEM_ERROR")


def _use(monkeypatch, fake: FakePay) -> FakePay:
    monkeypatch.setattr(pay, "pay_client_for", lambda db: fake)
    return fake


def test_close_expired_returns_flowers_and_stock(db, client):
    p, h, o = _placed(client, db)
    assert balance(client, h) == 800 and _stock(db, p.id) == 9
    _expire(db, o["id"])
    assert close_expired(db) == 1
    order = _order(db, o["id"])
    assert order.status == "closed" and order.closed_at is not None
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10
    last = _ledger(db, _uid(client, h))[-1]
    assert (last.reason, last.delta, last.ref_type, last.ref_id) == ("refund", 1500, "order", o["id"])
    assert _pay_row(db, o["id"]).status == "closed"
    # Already closed: a second run has nothing to do.
    assert close_expired(db) == 0
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10


def test_close_expired_without_flowers_skips_refund(db, client):
    p, h, o = _placed(client, db, flowers=0)
    _expire(db, o["id"])
    assert close_expired(db) == 1
    assert _order(db, o["id"]).status == "closed" and _stock(db, p.id) == 10
    assert _ledger(db, _uid(client, h)) == []


def test_close_expired_but_paid_becomes_paid(db, client):
    p, h, o = _placed(client, db)
    _expire(db, o["id"])
    row = _pay_row(db, o["id"])
    row.status = "success"
    db.commit()
    assert close_expired(db) == 0
    order = _order(db, o["id"])
    assert order.status == "pending_shipment" and order.paid_at is not None and order.closed_at is None
    assert balance(client, h) == 800 and _stock(db, p.id) == 9
    assert _pay_row(db, o["id"]).status == "success"


def test_close_expired_skips_unexpired(db, client):
    p, h, o = _placed(client, db)
    assert close_expired(db) == 0
    _assert_untouched(client, db, p, h, o)


def test_close_not_exist_closes_locally(db, client, monkeypatch):
    """WeChat never saw the order (the user never tapped 支付): close it locally."""
    p, h, o = _placed(client, db)
    _expire(db, o["id"])
    fake = _use(monkeypatch, FakePay(default="NOT_EXIST"))
    assert close_expired(db) == 1
    no = _order(db, o["id"]).out_trade_no
    assert fake.calls == [("query", no), ("close", no)]
    assert _order(db, o["id"]).status == "closed"
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10


def test_close_already_closed_on_wechat_skips_close(db, client, monkeypatch):
    """WeChat already reports CLOSED: don't close again (a repeat close may be rejected)."""
    p, h, o = _placed(client, db)
    _expire(db, o["id"])
    fake = _use(monkeypatch, FakePay(default="CLOSED", close_error=True))
    assert close_expired(db) == 1
    assert fake.calls == [("query", _order(db, o["id"]).out_trade_no)]
    assert _order(db, o["id"]).status == "closed" and _pay_row(db, o["id"]).status == "closed"
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10


def test_close_pay_error_on_close_leaves_order(db, client, monkeypatch):
    p, h, o = _placed(client, db)
    _expire(db, o["id"])
    _use(monkeypatch, FakePay(close_error=True))
    assert close_expired(db) == 0
    _assert_untouched(client, db, p, h, o)


def test_close_pay_error_on_query_leaves_order(db, client, monkeypatch):
    p, h, o = _placed(client, db)
    _expire(db, o["id"])
    fake = _use(monkeypatch, FakePay(query_error=True))
    assert close_expired(db) == 0
    assert [c[0] for c in fake.calls] == ["query"]
    _assert_untouched(client, db, p, h, o)


def test_close_expired_continues_after_failure(db, client, monkeypatch):
    p = cash_product(db)
    _, bad = _place(client, p, "user_a")
    h2, good = _place(client, p, "user_b")
    _expire(db, bad["id"])
    _expire(db, good["id"])
    bad_no = _order(db, bad["id"]).out_trade_no
    # Paid on WeChat's side but for a different amount: mark_paid flags it and the job moves on.
    _use(monkeypatch, FakePay(states={bad_no: TradeState("SUCCESS", "wx_bad", 1)}))
    assert close_expired(db) == 1
    assert _order(db, bad["id"]).status == "pending_payment"
    assert _pay_row(db, bad["id"]).status == "abnormal"
    assert _order(db, good["id"]).status == "closed" and balance(client, h2) == 2300
    assert _stock(db, p.id) == 9


def _abnormal(db, order_id):
    row = _pay_row(db, order_id)
    row.status = "abnormal"
    db.commit()


def test_close_expired_skips_abnormal_pay_row(db, client, monkeypatch):
    p, h, o = _placed(client, db)
    _expire(db, o["id"])
    _abnormal(db, o["id"])
    fake = _use(monkeypatch, FakePay(default="NOTPAY"))
    assert close_expired(db) == 0
    assert [c[0] for c in fake.calls] == ["query"]  # asked, never closed
    order = _order(db, o["id"])
    assert order.status == "pending_payment" and order.paid_at is None
    assert balance(client, h) == 800 and _stock(db, p.id) == 9
    assert _pay_row(db, o["id"]).status == "abnormal"


def test_close_expired_marks_paid_abnormal_row_when_wechat_says_success(db, client, monkeypatch):
    p, h, o = _placed(client, db)
    _expire(db, o["id"])
    _abnormal(db, o["id"])
    out_trade_no = _order(db, o["id"]).out_trade_no
    fake = _use(monkeypatch, FakePay({out_trade_no: TradeState("SUCCESS", "4200TXN", o["pay_amount"])}))
    assert close_expired(db) == 0
    assert [c[0] for c in fake.calls] == ["query"]
    order = _order(db, o["id"])
    assert order.status == "pending_shipment" and order.transaction_id == "4200TXN"
    assert _pay_row(db, o["id"]).status == "success"
    assert balance(client, h) == 800 and _stock(db, p.id) == 9


def test_close_expired_abnormal_row_wrong_amount_stays_abnormal(db, client, monkeypatch, caplog):
    _, _, o = _placed(client, db)
    _expire(db, o["id"])
    _abnormal(db, o["id"])
    out_trade_no = _order(db, o["id"]).out_trade_no
    _use(monkeypatch, FakePay({out_trade_no: TradeState("SUCCESS", "4200TXN", 1)}))
    for _ in range(2):  # every minute: a warning, never a fresh ERROR
        caplog.clear()
        assert close_expired(db) == 0
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert any("abnormal payment" in r.getMessage() for r in caplog.records)
    assert _order(db, o["id"]).status == "pending_payment"
    assert _pay_row(db, o["id"]).status == "abnormal"


def test_close_expired_max_orders(db, client, monkeypatch):
    p = cash_product(db)
    _, o1 = _place(client, p, openid="user_a")
    _, o2 = _place(client, p, openid="user_b")
    _expire(db, o1["id"])
    _expire(db, o2["id"])
    _use(monkeypatch, FakePay())
    assert close_expired(db, max_orders=1) == 1
    assert _order(db, o1["id"]).status == "closed"  # oldest first
    assert _order(db, o2["id"]).status == "pending_payment"
    assert close_expired(db) == 1


def test_my_orders_lazy_close_is_capped(db, client, monkeypatch):
    p = cash_product(db)
    p2 = cash_product(db, name="测试护膝")
    h, o1 = _place(client, p)
    r = client.post(f"{API}/orders", headers=h, json={"product_id": p2.id, "quantity": 1, "address": ADDRESS,
        "expected_quote": cash_quote(client, h, p2.id)})
    o2 = r.json()
    _expire(db, o1["id"])
    _expire(db, o2["id"])
    fake = _use(monkeypatch, FakePay())
    statuses = {o["id"]: o["status"] for o in client.get(f"{API}/me/orders", headers=h).json()}
    assert statuses == {o1["id"]: "closed", o2["id"]: "pending_payment"}
    assert [c[0] for c in fake.calls] == ["query", "close"]


def test_my_orders_lazy_close_skips_abnormal_order(db, client, monkeypatch):
    p = cash_product(db)
    p2 = cash_product(db, name="测试护膝")
    h, o1 = _place(client, p)
    r = client.post(f"{API}/orders", headers=h, json={"product_id": p2.id, "quantity": 1, "address": ADDRESS,
        "expected_quote": cash_quote(client, h, p2.id)})
    o2 = r.json()
    _expire(db, o1["id"])
    _expire(db, o2["id"])
    _abnormal(db, o1["id"])  # the oldest one
    fake = _use(monkeypatch, FakePay())
    statuses = {o["id"]: o["status"] for o in client.get(f"{API}/me/orders", headers=h).json()}
    assert statuses == {o1["id"]: "pending_payment", o2["id"]: "closed"}
    o1_no = _order(db, o1["id"]).out_trade_no
    assert all(no != o1_no for _, no in fake.calls)  # never queried on the page load


def test_pay_expired_order(client, db):
    p, h, o = _placed(client, db)
    _expire(db, o["id"])
    r = client.post(f"{API}/orders/{o['id']}/pay", headers=h)
    assert r.status_code == 400 and r.json()["detail"] == "订单已超时，请重新下单"
    assert _order(db, o["id"]).status == "closed"
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10


def test_pay_expired_order_pay_error(client, db, monkeypatch):
    p, h, o = _placed(client, db)
    _expire(db, o["id"])
    _use(monkeypatch, FakePay(close_error=True))
    r = client.post(f"{API}/orders/{o['id']}/pay", headers=h)
    assert r.status_code == 400 and r.json()["detail"] == "订单已超时，请重新下单"
    _assert_untouched(client, db, p, h, o)


def test_cancel_pending_payment(client, db):
    p, h, o = _placed(client, db)
    r = client.post(f"{API}/orders/{o['id']}/cancel", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "closed" and r.json()["status_text"] == "已关闭"
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10
    assert _pay_row(db, o["id"]).status == "closed"
    r = client.post(f"{API}/orders/{o['id']}/cancel", headers=h)
    assert r.status_code == 400
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10


def test_cancel_pending_payment_already_paid(client, db):
    p, h, o = _placed(client, db)
    row = _pay_row(db, o["id"])
    row.status = "success"
    db.commit()
    r = client.post(f"{API}/orders/{o['id']}/cancel", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "refunded"  # paid meanwhile: marked paid, then refunded in full
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10


def test_cancel_pending_payment_pay_error(client, db, monkeypatch):
    p, h, o = _placed(client, db)
    _use(monkeypatch, FakePay(close_error=True))
    r = client.post(f"{API}/orders/{o['id']}/cancel", headers=h)
    assert r.status_code == 502 and r.json()["detail"] == "微信支付暂时不可用，请稍后再试"
    _assert_untouched(client, db, p, h, o)


def test_me_orders_lazy_close(client, db):
    p = cash_product(db)
    h, o = _place(client, p, "user_a")
    _, other = _place(client, p, "user_b")
    _expire(db, o["id"])
    _expire(db, other["id"])
    r = client.get(f"{API}/me/orders", headers=h)
    assert r.status_code == 200, r.text
    mine = next(i for i in r.json() if i["id"] == o["id"])
    assert mine["status"] == "closed"
    assert balance(client, h) == 2300
    # Only the caller's own orders are closed here.
    assert _order(db, other["id"]).status == "pending_payment"


def test_me_orders_survives_close_failure(client, db, monkeypatch):
    _, h, o = _placed(client, db)
    _expire(db, o["id"])

    def boom(db):
        raise RuntimeError("pay client unavailable")

    monkeypatch.setattr(pay, "pay_client_for", boom)
    r = client.get(f"{API}/me/orders", headers=h)
    assert r.status_code == 200, r.text
    assert next(i for i in r.json() if i["id"] == o["id"])["status"] == "pending_payment"


def test_jobs_cli(db, client, session_factory, capsys, monkeypatch):
    p, h, o = _placed(client, db)
    _expire(db, o["id"])
    monkeypatch.setattr(jobs, "SessionLocal", session_factory)
    assert jobs.main(["close-expired"]) == 0
    assert capsys.readouterr().out.strip() == "closed 1 orders"
    assert _order(db, o["id"]).status == "closed" and _stock(db, p.id) == 10


def test_jobs_cli_quiet_when_nothing_closed(db, client, session_factory, capsys, monkeypatch):
    _placed(client, db)  # not expired
    monkeypatch.setattr(jobs, "SessionLocal", session_factory)
    assert jobs.main(["close-expired"]) == 0
    assert capsys.readouterr().out == ""


def test_jobs_cli_off_mode(db, client, session_factory, capsys, monkeypatch):
    _, _, o = _placed(client, db)
    _expire(db, o["id"])
    monkeypatch.setattr(jobs, "SessionLocal", session_factory)
    monkeypatch.setenv("WECHAT_PAY_MODE", "off")
    from app.config import get_settings

    get_settings.cache_clear()
    try:
        assert jobs.main(["close-expired"]) == 0
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    assert capsys.readouterr().out == ""
    assert _order(db, o["id"]).status == "pending_payment"


def test_ledger_consistent_after_close(db, client):
    p, h, o = _placed(client, db)
    uid = _uid(client, h)
    # Debt that arose after the order was placed (balance spent, then a clawback overshot).
    user = lock_user(db, uid)
    apply_delta(db, user, -800, "admin_adjust")
    user.flower_debt = 500
    db.commit()
    _expire(db, o["id"])
    assert close_expired(db) == 1

    db.expire_all()
    user = db.get(User, uid)
    rows = _ledger(db, uid)
    assert user.flower_balance == sum(e.delta for e in rows)
    repaid = -sum(e.delta for e in rows if e.reason == "debt_repay")
    assert repaid == 500 and user.flower_debt == 500 - repaid
    refund = next(e for e in rows if e.reason == "refund")
    assert (refund.delta, refund.ref_type, refund.ref_id) == (1500, "order", o["id"])
    assert user.flower_balance == 1000 and _stock(db, p.id) == 10


def test_pay_on_expired_order_already_paid_says_paid(client, db, monkeypatch):
    # The user paid just before expiry but the notify has not arrived: /pay finds the payment while
    # closing. Telling them to order again would make them pay twice.
    p, h, o = _placed(client, db)
    _expire(db, o["id"])
    no = _order(db, o["id"]).out_trade_no
    _use(monkeypatch, FakePay({no: TradeState("SUCCESS", "4200TXN", 2490)}))
    r = client.post(f"{API}/orders/{o['id']}/pay", headers=h)
    assert r.status_code == 400 and r.json()["detail"] == "订单已支付成功，请在订单中查看"
    assert _order(db, o["id"]).status == "pending_shipment"


def test_settle_job_reports_only_new_tiers(db, client, session_factory, capsys, monkeypatch):
    # vote-opc-settle.timer runs this every 5 minutes; a month already settled is left alone, quietly.
    u = client.get("/api/v1/me", headers=login(client, "opc_job_mgr")).json()
    r = client.post("/api/v1/admin/opc/promoters", headers=ADMIN, json={
        "name": "主理人", "type": "OPC_MANAGER", "user_id": u["id"], "invite_code": "OPCJOB01"})
    assert r.status_code in (200, 201), r.text
    monkeypatch.setattr(jobs, "SessionLocal", session_factory)
    assert jobs.main(["settle-monthly-tiers"]) == 0
    assert capsys.readouterr().out.strip() == "settled 1 OPC monthly tiers"
    assert jobs.main(["settle-monthly-tiers"]) == 0
    assert capsys.readouterr().out == ""


def _mismatched(client, db, monkeypatch, **fake_kw):
    """An expired order WeChat reports paid with a different amount (1 cent instead of 24.90):
    the pay row is `abnormal` and the order still holds the flowers and the stock."""
    p, h, o = _placed(client, db)
    _expire(db, o["id"])
    no = _order(db, o["id"]).out_trade_no
    fake = _use(monkeypatch, FakePay({no: TradeState("SUCCESS", "4200TXN", 1)}, **fake_kw))
    for _ in range(2):  # the job never closes it on its own
        assert close_expired(db) == 0
    assert _order(db, o["id"]).status == "pending_payment" and _pay_row(db, o["id"]).status == "abnormal"
    assert balance(client, h) == 800 and _stock(db, p.id) == 9
    return p, h, o, no, fake


def test_admin_refund_amount_mismatch_order(client, db, monkeypatch):
    """The operator refunds what WeChat actually received; flowers and stock go back once."""
    p, h, o, no, fake = _mismatched(client, db, monkeypatch)
    r = client.post(f"{API}/admin/orders/{o['id']}/refund", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "refunded"
    assert [c for c in fake.calls if c[0] == "refund"] == [("refund", no, 1)]
    refund = db.scalars(select(Payment).where(Payment.order_id == o["id"], Payment.kind == "refund")).one()
    assert (refund.amount, refund.status) == (1, "success")
    assert _pay_row(db, o["id"]).status == "abnormal"  # the evidence stays
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10
    assert [e.reason for e in _ledger(db, _uid(client, h))] == ["admin_adjust", "cash_deduct", "refund"]
    # Final: nothing releases the flowers or the stock a second time.
    assert close_expired(db) == 0
    assert client.post(f"{API}/admin/orders/{o['id']}/refund", headers=ADMIN).status_code == 400
    assert client.post(f"{API}/orders/{o['id']}/cancel", headers=h).status_code == 400
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10


def test_admin_refund_amount_mismatch_fails_then_mark_offline(client, db, monkeypatch):
    p, h, o, _, _ = _mismatched(client, db, monkeypatch, refund_error=True)
    r = client.post(f"{API}/admin/orders/{o['id']}/refund", headers=ADMIN)
    assert r.status_code == 200 and r.json()["status"] == "refunding", r.text
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10
    r = client.post(f"{API}/admin/orders/{o['id']}/refund/mark-offline", json={"note": "商户平台退款"}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["status"] == "refunded", r.text
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10
    assert [e.reason for e in _ledger(db, _uid(client, h))].count("refund") == 1


def test_admin_refund_abnormal_order_not_paid_on_wechat_rejected(client, db, monkeypatch):
    """An abnormal pay row WeChat does not report as paid (e.g. a foreign-merchant notify):
    there is nothing to refund, so the operator is refused and nothing changes."""
    p, h, o = _placed(client, db)
    _expire(db, o["id"])
    _abnormal(db, o["id"])
    fake = _use(monkeypatch, FakePay(default="NOTPAY"))
    r = client.post(f"{API}/admin/orders/{o['id']}/refund", headers=ADMIN)
    assert r.status_code == 400, r.text
    assert not [c for c in fake.calls if c[0] == "refund"]
    assert _order(db, o["id"]).status == "pending_payment"
    assert balance(client, h) == 800 and _stock(db, p.id) == 9


@pytest.mark.parametrize("state", ["REFUND", "REVOKED", "PAYERROR"])
def test_close_final_unpaid_state_closes_locally(db, client, monkeypatch, state):
    """WeChat reports a final state where the money is not with us (REFUND: paid, then refunded
    on the merchant platform). WeChat rejects a close for it, so only close locally."""
    p, h, o = _placed(client, db)
    _expire(db, o["id"])
    no = _order(db, o["id"]).out_trade_no
    fake = _use(monkeypatch, FakePay({no: TradeState(state, "4200TXN", 2490)}, close_error=True))
    assert close_expired(db) == 1
    assert fake.calls == [("query", no)]
    assert _order(db, o["id"]).status == "closed" and _pay_row(db, o["id"]).status == "closed"
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10
    assert close_expired(db) == 0
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10


def test_cancel_wechat_refund_state_closes(client, db, monkeypatch):
    p, h, o = _placed(client, db)
    no = _order(db, o["id"]).out_trade_no
    _use(monkeypatch, FakePay({no: TradeState("REFUND", "4200TXN", 2490)}, close_error=True))
    r = client.post(f"{API}/orders/{o['id']}/cancel", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "closed", r.text
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10


@pytest.mark.parametrize("month", ["2026-13", "2026-00", "2026-1", "26-01", "abc", "2026-01-01"])
def test_settle_job_rejects_bad_month(db, session_factory, capsys, monkeypatch, month):
    monkeypatch.setattr(jobs, "SessionLocal", session_factory)
    with pytest.raises(SystemExit) as exc:
        jobs.main(["settle-monthly-tiers", "--month", month])
    assert exc.value.code != 0
    assert "YYYY-MM" in capsys.readouterr().err
