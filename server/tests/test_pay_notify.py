import json

import pytest
from sqlalchemy import select

from app import pay
from app.config import get_settings
from app.models import Order, Payment
from tests.test_cash_orders import _placed
from tests.test_cash_shop import off_mode  # noqa: F401  (fixture)
from tests.test_wechat_pay_client import (
    APPID,
    MCHID,
    PLATFORM_KEY,
    PUBKEY_ID,
    WRONG_KEY,
    _capture,
    _notify,
)

NOTIFY = "/api/v1/pay/wechat/notify"
TXN = "4200000000000000000000000009"


def signed_notify(client_keys: dict, resource: dict) -> tuple[dict, bytes]:
    """Encrypt `resource` as WeChat would and sign the body.

    `client_keys` may carry `key` (platform signing key) and `serial`; defaults are valid."""
    return _notify(
        resource,
        key=client_keys.get("key", PLATFORM_KEY),
        serial=client_keys.get("serial", PUBKEY_ID),
    )


def resource_for(order: dict, db, **over) -> dict:
    out_trade_no = db.get(Order, order["id"]).out_trade_no
    base = {
        "mchid": MCHID,
        "appid": APPID,
        "out_trade_no": out_trade_no,
        "transaction_id": TXN,
        "trade_state": "SUCCESS",
        "amount": {"total": order["pay_amount"], "payer_total": order["pay_amount"], "currency": "CNY"},
    }
    return {**base, **over}


@pytest.fixture()
def wx(monkeypatch):
    """A real WechatPayClient behind pay_client_for, with matching mchid/appid in settings."""
    monkeypatch.setenv("WECHAT_PAY_MCHID", MCHID)
    monkeypatch.setenv("WECHAT_APPID", APPID)
    get_settings.cache_clear()
    _, live = _capture(None)
    monkeypatch.setattr(pay, "pay_client_for", lambda db: live)
    yield live
    monkeypatch.undo()
    get_settings.cache_clear()


def _post(client, headers, body):
    return client.post(NOTIFY, content=body, headers={**headers, "Content-Type": "application/json"})


def _state(db, order_id):
    db.expire_all()
    order = db.get(Order, order_id)
    rows = list(db.scalars(select(Payment).where(Payment.order_id == order_id, Payment.kind == "pay")))
    return order, rows


def test_notify_success_marks_paid(client, db, wx):
    _, _, o = _placed(client, db)
    headers, body = signed_notify({}, resource_for(o, db))
    r = _post(client, headers, body)
    assert r.status_code == 204
    order, rows = _state(db, o["id"])
    assert order.status == "pending_shipment" and order.transaction_id == TXN
    assert len(rows) == 1 and rows[0].status == "success" and rows[0].wx_id == TXN
    assert rows[0].notify_raw["out_trade_no"] == order.out_trade_no


def test_notify_duplicate_idempotent(client, db, wx):
    _, _, o = _placed(client, db)
    headers, body = signed_notify({}, resource_for(o, db))
    assert _post(client, headers, body).status_code == 204
    order, _ = _state(db, o["id"])
    paid_at = order.paid_at
    assert _post(client, headers, body).status_code == 204
    order, rows = _state(db, o["id"])
    assert order.status == "pending_shipment" and order.paid_at == paid_at
    assert len(rows) == 1 and rows[0].status == "success"


def test_notify_bad_signature(client, db, wx):
    _, _, o = _placed(client, db)
    headers, body = signed_notify({"key": WRONG_KEY}, resource_for(o, db))
    r = _post(client, headers, body)
    assert r.status_code == 401 and r.json() == {"code": "FAIL", "message": "签名错误"}
    order, rows = _state(db, o["id"])
    assert order.status == "pending_payment" and rows[0].status == "pending"


def test_notify_amount_mismatch(client, db, wx):
    _, _, o = _placed(client, db)
    res = resource_for(o, db, amount={"total": o["pay_amount"] - 1})
    headers, body = signed_notify({}, res)
    assert _post(client, headers, body).status_code == 200
    order, rows = _state(db, o["id"])
    assert order.status == "pending_payment" and order.transaction_id is None
    assert rows[0].status == "abnormal"


@pytest.mark.parametrize("field", ["mchid", "appid"])
def test_notify_wrong_merchant_or_app(client, db, wx, field):
    _, _, o = _placed(client, db)
    headers, body = signed_notify({}, resource_for(o, db, **{field: "someone_else"}))
    assert _post(client, headers, body).status_code == 200
    order, rows = _state(db, o["id"])
    assert order.status == "pending_payment" and order.transaction_id is None
    assert rows[0].status == "abnormal"


def test_notify_unknown_out_trade_no_acks(client, db, wx, caplog):
    _, _, o = _placed(client, db)
    headers, body = signed_notify({}, resource_for(o, db, out_trade_no="NOSUCHORDER"))
    with caplog.at_level("WARNING"):
        assert _post(client, headers, body).status_code == 204
    assert "NOSUCHORDER" in caplog.text
    order, _ = _state(db, o["id"])
    assert order.status == "pending_payment"


def test_notify_not_success_state_ignored(client, db, wx):
    _, _, o = _placed(client, db)
    headers, body = signed_notify({}, resource_for(o, db, trade_state="CLOSED"))
    assert _post(client, headers, body).status_code == 204
    order, rows = _state(db, o["id"])
    assert order.status == "pending_payment" and rows[0].status == "pending"


def test_notify_system_error_500(client, db, wx, monkeypatch):
    _, _, o = _placed(client, db)

    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr("app.routers.pay.mark_paid", boom)
    headers, body = signed_notify({}, resource_for(o, db))
    r = _post(client, headers, body)
    assert r.status_code == 500 and r.json() == {"code": "FAIL", "message": "系统错误"}
    order, _ = _state(db, o["id"])
    assert order.status == "pending_payment"


def test_notify_off_mode_404(client, db, off_mode):
    r = client.post(NOTIFY, content=json.dumps({}).encode())
    assert r.status_code == 404


def test_refund_notify_unsigned_rejected(client, db, wx):
    r = client.post("/api/v1/pay/wechat/refund-notify", content=b"{}")
    assert r.status_code == 401 and r.json() == {"code": "FAIL", "message": "签名错误"}
