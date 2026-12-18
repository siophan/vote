from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.models import FlowerLedger, Order, Payment, Product, User
from app.services.ledger import apply_delta, lock_user
from app.services.orders import lock_order
from app.services.payments import PayAmountMismatch, mark_paid
from tests.conftest import cash_quote, balance, fund, login
from tests.test_cash_shop import cash_product, off_mode  # noqa: F401  (fixture)
from tests.test_shop import ADDRESS

API = "/api/v1"


def _uid(client, h) -> int:
    return client.get(f"{API}/me", headers=h).json()["id"]


def _order(client, h, product_id, **extra):
    body = {"product_id": product_id, "quantity": 1, "address": ADDRESS, **extra}
    body["expected_quote"] = cash_quote(client, h, product_id, body.get("use_flowers", True))
    return client.post(f"{API}/orders", json=body, headers=h)


def _ledger(db, uid) -> list[FlowerLedger]:
    db.expire_all()
    return list(db.scalars(select(FlowerLedger).where(FlowerLedger.user_id == uid).order_by(FlowerLedger.id)))


def _pay_row(db, order_id) -> Payment:
    db.expire_all()
    return db.scalars(select(Payment).where(Payment.order_id == order_id, Payment.kind == "pay")).one()


def _stock(db, product_id) -> int:
    db.expire_all()
    return db.get(Product, product_id).stock


def _placed(client, db, flowers=2300):
    """A user with `flowers` and a fresh pending cash order for a 39.90 product (cap 15.00)."""
    p = cash_product(db)
    h = login(client)
    if flowers:
        fund(client, h, flowers)
    r = _order(client, h, p.id)
    assert r.status_code == 200, r.text
    return p, h, r.json()


def test_cash_order_pending_payment(client, db):
    p, h, o = _placed(client, db)
    assert o["status"] == "pending_payment" and o["status_text"] == "待付款"
    assert (o["cash_total"], o["deduct_cash"], o["deduct_flowers"], o["pay_amount"]) == (3990, 1500, 1500, 2490)
    assert o["total_price"] == 1500 and o["paid_at"] is None
    assert balance(client, h) == 800
    last = _ledger(db, _uid(client, h))[-1]
    assert (last.reason, last.delta, last.ref_type, last.ref_id) == ("cash_deduct", -1500, "order", o["id"])
    assert _stock(db, p.id) == 9
    expire = datetime.fromisoformat(o["expire_at"])
    assert abs(expire - (datetime.now(UTC) + timedelta(minutes=15))) < timedelta(minutes=1)

    order = db.get(Order, o["id"])
    assert order.out_trade_no.startswith("LHL") and len(order.out_trade_no) == 23
    assert order.out_trade_no[11:19] == f"{o['id']:08d}" and order.flower_rate == 100
    pay = _pay_row(db, o["id"])
    assert (pay.out_no, pay.amount, pay.status) == (order.out_trade_no, 2490, "pending")


def test_cash_order_without_flowers(client, db):
    p = cash_product(db)
    h = login(client)
    fund(client, h, 2300)
    r = _order(client, h, p.id, use_flowers=False)
    assert r.status_code == 200, r.text
    assert (r.json()["deduct_flowers"], r.json()["pay_amount"], r.json()["total_price"]) == (0, 3990, 0)
    assert balance(client, h) == 2300
    assert [e.reason for e in _ledger(db, _uid(client, h))] == ["admin_adjust"]
    assert _pay_row(db, r.json()["id"]).amount == 3990


def test_cash_order_requires_address_and_qty1(client, db):
    p = cash_product(db)
    h = login(client)
    fund(client, h, 2300)
    r = client.post(f"{API}/orders", json={"product_id": p.id, "quantity": 1}, headers=h)
    assert r.status_code == 400 and r.json()["detail"] == "请填写收货地址（收货人、手机号、详细地址）"
    r = _order(client, h, p.id, quantity=2)
    assert r.status_code == 400 and r.json()["detail"] == "现金商品每单只能买 1 件"
    assert balance(client, h) == 2300 and _stock(db, p.id) == 10


def test_cash_order_out_of_stock(client, db):
    p = cash_product(db, stock=0)
    h = login(client)
    r = _order(client, h, p.id)
    assert r.status_code == 400 and r.json()["detail"] == "库存不足"


def test_duplicate_pending_order_rejected(client, db):
    p, h, _ = _placed(client, db)
    r = _order(client, h, p.id)
    assert r.status_code == 400 and r.json()["detail"] == "你有一笔该商品的待付款订单，请先去支付或取消"
    assert balance(client, h) == 800 and _stock(db, p.id) == 9


def test_expired_pending_order_does_not_block_reorder(client, db):
    p, h, old = _placed(client, db)
    db.execute(update(Order).where(Order.id == old["id"]).values(expire_at=datetime.now(UTC) - timedelta(seconds=5)))
    db.commit()
    fund(client, h, 1500)  # the expired order still holds its 1500 flowers until the job closes it
    r = _order(client, h, p.id)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending_payment" and r.json()["id"] != old["id"]
    assert _stock(db, p.id) == 8


def test_balance_change_requires_new_quote(client, db):
    p = cash_product(db)
    h = login(client)
    fund(client, h, 2300)
    q = client.post(f"{API}/orders/quote", json={"product_id": p.id}, headers=h).json()
    assert q["deduct_flowers"] == 1500
    apply_delta(db, lock_user(db, _uid(client, h)), -2000, "admin_adjust")
    db.commit()
    old = {"product_id": p.id, "address": ADDRESS, "expected_quote": q}
    assert client.post(f"{API}/orders", json=old, headers=h).status_code == 409
    assert balance(client, h) == 300
    r = _order(client, h, p.id)
    assert r.status_code == 200, r.text
    assert (r.json()["deduct_flowers"], r.json()["deduct_cash"], r.json()["pay_amount"]) == (300, 300, 3690)
    assert balance(client, h) == 0


def test_cash_order_with_debt_pays_full_cash(client, db):
    p = cash_product(db)
    h = login(client)
    uid = _uid(client, h)
    db.get(User, uid).flower_debt = 3
    db.commit()
    r = _order(client, h, p.id, use_flowers=True)
    assert r.status_code == 200, r.text
    o = r.json()
    assert (o["status"], o["deduct_flowers"], o["pay_amount"]) == ("pending_payment", 0, 3990)
    assert not [e for e in _ledger(db, uid) if e.reason == "cash_deduct"]


def test_flower_order_still_blocked_with_debt(client, db):
    h = login(client)
    fund(client, h, 5000)
    db.get(User, _uid(client, h)).flower_debt = 3
    db.commit()
    r = client.post(f"{API}/orders", headers=h, json={"product_id": 1, "address": ADDRESS})
    assert r.status_code == 400 and r.json()["detail"] == "账户有待处理的小红花欠款"
    assert balance(client, h) == 5000


def test_off_mode_rejects_cash_order(client, db, off_mode):  # noqa: F811
    p = cash_product(db)
    h = login(client)
    r = client.post(f"{API}/orders", headers=h, json={"product_id": p.id, "address": ADDRESS})
    assert r.status_code == 400 and r.json()["detail"] == "现金支付暂未开通"
    assert _stock(db, p.id) == 10


def test_pay_params_mock_and_reuse(client, db):
    _, h, o = _placed(client, db)
    r1 = client.post(f"{API}/orders/{o['id']}/pay", headers=h)
    assert r1.status_code == 200, r1.text
    p1 = r1.json()
    assert p1["mock"] is True
    assert set(p1) == {"timeStamp", "nonceStr", "package", "signType", "paySign", "mock"}
    p2 = client.post(f"{API}/orders/{o['id']}/pay", headers=h).json()
    assert p2["package"] == p1["package"]
    order = db.get(Order, o["id"])
    db.refresh(order)
    assert p1["package"] == f"prepay_id={order.prepay_id}" and order.prepay_at is not None


def test_prepay_description_truncated_to_127_utf8_bytes(client, db, monkeypatch):
    from app.pay.mock import MockPayClient

    seen = []
    real = MockPayClient.prepay

    def spy(self, out_trade_no, description, amount, openid, time_expire):
        seen.append(description)
        return real(self, out_trade_no, description, amount, openid, time_expire)

    monkeypatch.setattr(MockPayClient, "prepay", spy)
    p = cash_product(db, name="ab" + "长" * 60)  # 182 UTF-8 bytes
    h = login(client)
    o = _order(client, h, p.id).json()
    r = client.post(f"{API}/orders/{o['id']}/pay", headers=h)
    assert r.status_code == 200, r.text
    # 127 bytes would split the 42nd 长 (2 + 41*3 = 125): stop before it.
    assert seen == ["ab" + "长" * 41]


def test_pay_params_reprepay_when_stale(client, db, monkeypatch):
    _, h, o = _placed(client, db)
    client.post(f"{API}/orders/{o['id']}/pay", headers=h)
    order = db.get(Order, o["id"])
    order.prepay_id = "stale"
    order.prepay_at = datetime.now(UTC) - timedelta(hours=3)
    db.commit()
    p = client.post(f"{API}/orders/{o['id']}/pay", headers=h).json()
    assert p["package"] != "prepay_id=stale"


def test_pay_expired_order(client, db):
    _, h, o = _placed(client, db)
    order = db.get(Order, o["id"])
    order.expire_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    r = client.post(f"{API}/orders/{o['id']}/pay", headers=h)
    assert r.status_code == 400 and r.json()["detail"] == "订单已超时，请重新下单"


def test_mock_succeed_marks_paid(client, db):
    _, h, o = _placed(client, db)
    client.post(f"{API}/orders/{o['id']}/pay", headers=h)
    r = client.post(f"{API}/pay/mock/{o['id']}/succeed", headers=h)
    assert r.status_code == 200, r.text
    paid = r.json()
    assert paid["status"] == "pending_shipment" and paid["paid_at"] is not None
    pay = _pay_row(db, o["id"])
    assert (pay.status, pay.wx_id) == ("success", f"MOCK{o['id']}")
    assert db.get(Order, o["id"]).transaction_id == f"MOCK{o['id']}"

    again = client.post(f"{API}/pay/mock/{o['id']}/succeed", headers=h).json()
    assert (again["status"], again["paid_at"]) == ("pending_shipment", paid["paid_at"])
    r = client.post(f"{API}/orders/{o['id']}/pay", headers=h)
    assert r.status_code == 400


def test_sync_after_mock_paid(client, db):
    _, h, o = _placed(client, db)
    r = client.post(f"{API}/orders/{o['id']}/sync", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "pending_payment"
    pay = _pay_row(db, o["id"])
    pay.status = "success"
    db.commit()
    r = client.post(f"{API}/orders/{o['id']}/sync", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending_shipment" and r.json()["paid_at"] is not None
    db.expire_all()
    order = db.get(Order, o["id"])
    assert order.transaction_id == f"mock_tx_{order.out_trade_no}"
    # Already paid: sync just reports the order.
    assert client.post(f"{API}/orders/{o['id']}/sync", headers=h).json()["status"] == "pending_shipment"


def test_pay_uses_order_snapshot_after_product_edit(client, db):
    p, h, o = _placed(client, db)
    product = db.get(Product, p.id)
    product.cash_price = 9900
    db.commit()
    r = client.post(f"{API}/pay/mock/{o['id']}/succeed", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending_shipment" and r.json()["pay_amount"] == 2490
    assert _pay_row(db, o["id"]).status == "success"


def test_mark_paid_amount_mismatch(client, db):
    _, _, o = _placed(client, db)
    order = lock_order(db, o["id"])
    with pytest.raises(PayAmountMismatch):
        mark_paid(db, order, "wx_tx_1", 1, {"amount": {"total": 1}})
    db.expire_all()
    order = db.get(Order, o["id"])
    assert order.status == "pending_payment" and order.paid_at is None and order.transaction_id is None
    pay = _pay_row(db, o["id"])
    assert (pay.status, pay.notify_raw) == ("abnormal", {"amount": {"total": 1}})


def test_other_user_cannot_pay(client, db):
    _, _, o = _placed(client, db)
    other = login(client, "user_b")
    for path in (f"orders/{o['id']}/pay", f"orders/{o['id']}/sync", f"pay/mock/{o['id']}/succeed"):
        r = client.post(f"{API}/{path}", headers=other)
        assert r.status_code == 404 and r.json()["detail"] == "订单不存在", path
    assert db.get(Order, o["id"]).status == "pending_payment"


def test_mock_succeed_404_outside_mock_mode(client, db, off_mode):  # noqa: F811
    h = login(client)
    r = client.post(f"{API}/pay/mock/1/succeed", headers=h)
    assert r.status_code == 404


def test_flower_order_unchanged(client, db):
    h = login(client)
    fund(client, h, 5000)
    r = client.post(f"{API}/orders", headers=h, json={"product_id": 1, "address": ADDRESS})
    assert r.status_code == 200, r.text
    o = r.json()
    assert (o["status"], o["total_price"], o["pay_amount"], o["cash_total"]) == ("pending_shipment", 680, 0, 0)
    assert o["expire_at"] is None and o["paid_at"] is None
    assert balance(client, h) == 4320
    assert db.get(Order, o["id"]).out_trade_no is None
