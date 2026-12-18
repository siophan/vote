"""WeChat Pay v3 client: request signing, response / notify verification,
AES-GCM decryption, and the mock client. Keys are generated in-process."""

import base64
import json
import os
import re
import time
from datetime import UTC, datetime

import httpx
import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException

from app import pay
from app.config import get_settings
from app.models import Order, Payment, Product, User
from app.pay import NotifyError, PayError, TradeState
from app.pay.mock import MockPayClient
from app.pay.wechat import WechatPayClient

MCHID = "1900000001"
APPID = "wx_test_appid"
CERT_SERIAL = "MERCHANTSERIAL123"
PUBKEY_ID = "PUB_KEY_ID_0114232134912410000000000000"
APIV3_KEY = "0123456789abcdef0123456789abcdef"
NOTIFY_BASE = "https://example.test/api/v1/pay/wechat"

MERCHANT_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PLATFORM_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
WRONG_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _sign(key, message: str) -> str:
    return base64.b64encode(key.sign(message.encode(), padding.PKCS1v15(), hashes.SHA256())).decode()


def _verify(public_key, signature: str, message: str) -> None:
    public_key.verify(
        base64.b64decode(signature), message.encode(), padding.PKCS1v15(), hashes.SHA256()
    )


def _signed_headers(body: bytes, key=PLATFORM_KEY, serial=PUBKEY_ID, ts: int | None = None) -> dict:
    ts = int(time.time()) if ts is None else ts
    nonce = "n" + os.urandom(8).hex()
    return {
        "Wechatpay-Timestamp": str(ts),
        "Wechatpay-Nonce": nonce,
        "Wechatpay-Signature": _sign(key, f"{ts}\n{nonce}\n{body.decode()}\n"),
        "Wechatpay-Serial": serial,
    }


def _response(status: int, data, key=PLATFORM_KEY, ts: int | None = None) -> httpx.Response:
    body = json.dumps(data).encode() if data is not None else b""
    return httpx.Response(status, content=body, headers=_signed_headers(body, key=key, ts=ts))


def _client(handler) -> WechatPayClient:
    return WechatPayClient(
        mchid=MCHID,
        appid=APPID,
        cert_serial=CERT_SERIAL,
        private_key=MERCHANT_KEY,
        public_key_id=PUBKEY_ID,
        public_key=PLATFORM_KEY.public_key(),
        apiv3_key=APIV3_KEY,
        notify_base=NOTIFY_BASE,
        http=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def _capture(response_data: dict | None, status: int = 200, key=PLATFORM_KEY):
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _response(status, response_data, key=key)

    return captured, _client(handler)


def _prepay(client: WechatPayClient) -> str:
    return client.prepay(
        out_trade_no="CM20261202000001",
        description="艾草暖腰带",
        amount=2490,
        openid="openid_abc",
        time_expire=datetime(2026, 12, 2, 2, 15, tzinfo=UTC),
    )


def test_authorization_header_verifies():
    captured, client = _capture({"prepay_id": "wx123"})
    assert _prepay(client) == "wx123"
    req = captured[0]
    assert req.method == "POST"
    assert req.url.path == "/v3/pay/transactions/jsapi"
    auth = req.headers["Authorization"]
    assert auth.startswith('WECHATPAY2-SHA256-RSA2048 mchid="')
    fields = dict(re.findall(r'(\w+)="([^"]*)"', auth))
    assert fields["mchid"] == MCHID
    assert fields["serial_no"] == CERT_SERIAL
    message = (
        f"POST\n/v3/pay/transactions/jsapi\n{fields['timestamp']}\n"
        f"{fields['nonce_str']}\n{req.content.decode()}\n"
    )
    _verify(MERCHANT_KEY.public_key(), fields["signature"], message)
    with pytest.raises(InvalidSignature):
        _verify(MERCHANT_KEY.public_key(), fields["signature"], message + "x")


def test_prepay_body():
    captured, client = _capture({"prepay_id": "wx123"})
    _prepay(client)
    body = json.loads(captured[0].content)
    assert body["appid"] == APPID and body["mchid"] == MCHID
    assert body["out_trade_no"] == "CM20261202000001"
    assert body["description"] == "艾草暖腰带"
    assert body["amount"]["total"] == 2490
    assert body["amount"]["currency"] == "CNY"
    assert body["payer"]["openid"] == "openid_abc"
    assert body["notify_url"].endswith("/notify")
    assert body["notify_url"] == f"{NOTIFY_BASE}/notify"
    assert "+08:00" in body["time_expire"]
    assert body["time_expire"] == "2026-12-02T10:15:00+08:00"


def test_response_signature_checked():
    _, client = _capture({"prepay_id": "wx123"}, key=WRONG_KEY)
    with pytest.raises(PayError):
        _prepay(client)


def test_response_wrong_serial_rejected():
    def handler(request):
        body = b'{"prepay_id": "wx123"}'
        return httpx.Response(200, content=body, headers=_signed_headers(body, serial="OTHER"))

    with pytest.raises(PayError):
        _prepay(_client(handler))


def test_pay_params_signature():
    _, client = _capture(None)
    params = client.pay_params("wx123")
    assert params["package"] == "prepay_id=wx123"
    assert params["signType"] == "RSA"
    message = f"{APPID}\n{params['timeStamp']}\n{params['nonceStr']}\nprepay_id=wx123\n"
    _verify(MERCHANT_KEY.public_key(), params["paySign"], message)


def _notify(resource: dict, key=PLATFORM_KEY, serial=PUBKEY_ID, ts: int | None = None):
    nonce = "aes" + os.urandom(6).hex()  # 12 chars, as WeChat sends
    ad = "transaction"
    ciphertext = AESGCM(APIV3_KEY.encode()).encrypt(
        nonce.encode(), json.dumps(resource).encode(), ad.encode()
    )
    body = json.dumps(
        {
            "id": "EV-2018022511223320873",
            "event_type": "TRANSACTION.SUCCESS",
            "resource_type": "encrypt-resource",
            "resource": {
                "algorithm": "AEAD_AES_256_GCM",
                "ciphertext": base64.b64encode(ciphertext).decode(),
                "associated_data": ad,
                "nonce": nonce,
                "original_type": "transaction",
            },
        }
    ).encode()
    return _signed_headers(body, key=key, serial=serial, ts=ts), body


RESOURCE = {
    "mchid": MCHID,
    "appid": APPID,
    "out_trade_no": "CM20261202000001",
    "transaction_id": "4200000000000000000000000001",
    "trade_state": "SUCCESS",
    "amount": {"total": 2490, "payer_total": 2490, "currency": "CNY"},
}


def test_parse_notify_roundtrip():
    _, client = _capture(None)
    headers, body = _notify(RESOURCE)
    assert client.parse_notify(headers, body) == RESOURCE
    # Header names are case-insensitive.
    assert client.parse_notify({k.lower(): v for k, v in headers.items()}, body) == RESOURCE


def test_parse_notify_bad_signature():
    _, client = _capture(None)
    headers, body = _notify(RESOURCE)
    tampered = body.replace(b"TRANSACTION.SUCCESS", b"TRANSACTION.SUCCESZ")
    with pytest.raises(NotifyError):
        client.parse_notify(headers, tampered)
    headers, body = _notify(RESOURCE, key=WRONG_KEY)
    with pytest.raises(NotifyError):
        client.parse_notify(headers, body)


def test_parse_notify_wrong_serial():
    _, client = _capture(None)
    headers, body = _notify(RESOURCE, serial="SOME_OTHER_KEY_ID")
    with pytest.raises(NotifyError):
        client.parse_notify(headers, body)


def test_parse_notify_stale_timestamp():
    _, client = _capture(None)
    for skew in (-360, 360):
        headers, body = _notify(RESOURCE, ts=int(time.time()) + skew)
        with pytest.raises(NotifyError):
            client.parse_notify(headers, body)


def test_parse_notify_missing_headers():
    _, client = _capture(None)
    _, body = _notify(RESOURCE)
    with pytest.raises(NotifyError):
        client.parse_notify({}, body)


def test_parse_notify_bad_ciphertext():
    _, client = _capture(None)
    headers, body = _notify(RESOURCE)
    data = json.loads(body)
    data["resource"]["associated_data"] = "refund"  # breaks the GCM tag check
    body = json.dumps(data).encode()
    headers = _signed_headers(body)
    with pytest.raises(NotifyError):
        client.parse_notify(headers, body)


def test_refund_processing():
    captured, client = _capture({"refund_id": "50000000382019052709732678859", "status": "PROCESSING"})
    assert client.refund("CM20261202000001", "RF20261202000001", 2490) == "PROCESSING"
    req = captured[0]
    assert req.url.path == "/v3/refund/domestic/refunds"
    body = json.loads(req.content)
    assert body["amount"]["refund"] == 2490
    assert body["amount"]["total"] == 2490
    assert body["amount"]["currency"] == "CNY"
    assert body["out_trade_no"] == "CM20261202000001"
    assert body["out_refund_no"] == "RF20261202000001"
    assert body["notify_url"] == f"{NOTIFY_BASE}/refund-notify"


def test_refund_unexpected_status_raises():
    _, client = _capture({"status": "ABNORMAL"})
    with pytest.raises(PayError):
        client.refund("CM20261202000001", "RF20261202000001", 2490)


def test_query_and_close():
    captured, client = _capture(
        {"trade_state": "SUCCESS", "transaction_id": "42000001", "amount": {"total": 2490}}
    )
    assert client.query("CM20261202000001") == TradeState("SUCCESS", "42000001", 2490)
    req = captured[0]
    assert req.method == "GET"
    assert str(req.url) == (
        f"https://api.mch.weixin.qq.com/v3/pay/transactions/out-trade-no/CM20261202000001?mchid={MCHID}"
    )
    fields = dict(re.findall(r'(\w+)="([^"]*)"', req.headers["Authorization"]))
    message = (
        f"GET\n/v3/pay/transactions/out-trade-no/CM20261202000001?mchid={MCHID}\n"
        f"{fields['timestamp']}\n{fields['nonce_str']}\n\n"
    )
    _verify(MERCHANT_KEY.public_key(), fields["signature"], message)

    captured, client = _capture(None, status=204)
    assert client.close("CM20261202000001") is None
    req = captured[0]
    assert req.url.path == "/v3/pay/transactions/out-trade-no/CM20261202000001/close"
    assert json.loads(req.content) == {"mchid": MCHID}


def test_query_notpay_has_no_transaction():
    _, client = _capture({"trade_state": "NOTPAY", "amount": {"total": 2490}})
    assert client.query("CM1") == TradeState("NOTPAY", None, 2490)


def test_http_error_raises_payerror():
    _, client = _capture({"code": "SYSTEM_ERROR", "message": "系统错误"}, status=500)
    with pytest.raises(PayError):
        _prepay(client)

    def boom(request):
        raise httpx.ConnectError("unreachable")

    with pytest.raises(PayError):
        _client(boom).close("CM1")


def _reply(status: int, data, ts: int | None = None) -> WechatPayClient:
    return _client(lambda request: _response(status, data, ts=ts))


NOT_EXIST = {"code": "ORDER_NOT_EXIST", "message": "订单不存在"}


def test_query_order_not_exist():
    assert _reply(404, NOT_EXIST).query("CM1") == TradeState("NOT_EXIST", None, None)


def test_query_other_errors_carry_status_and_code():
    with pytest.raises(PayError) as e:
        _reply(404, {"code": "RESOURCE_NOT_EXISTS", "message": "x"}).query("CM1")
    assert (e.value.status_code, e.value.code) == (404, "RESOURCE_NOT_EXISTS")
    with pytest.raises(PayError) as e:
        _reply(500, {"code": "SYSTEM_ERROR", "message": "系统错误"}).query("CM1")
    assert (e.value.status_code, e.value.code) == (500, "SYSTEM_ERROR")
    with pytest.raises(PayError) as e:
        _reply(404, None).query("CM1")  # 404 without a WeChat error body
    assert (e.value.status_code, e.value.code) == (404, None)


def test_close_order_not_exist_is_noop():
    assert _reply(404, NOT_EXIST).close("CM1") is None
    with pytest.raises(PayError) as e:
        _reply(400, {"code": "ORDERPAID", "message": "订单已支付"}).close("CM1")
    assert (e.value.status_code, e.value.code) == (400, "ORDERPAID")


@pytest.mark.parametrize("data", [["a"], "text", 3])
def test_non_object_bodies_raise_payerror(data):
    with pytest.raises(PayError) as e:
        _reply(500, data).query("CM1")
    assert e.value.status_code == 500 and e.value.code is None
    with pytest.raises(PayError):
        _reply(200, data).query("CM1")
    with pytest.raises(PayError):
        _reply(200, data).refund("CM1", "RF1", 1)


def test_null_success_body_raises_payerror():
    def handler(request):
        body = b"null"
        return httpx.Response(200, content=body, headers=_signed_headers(body))

    with pytest.raises(PayError):
        _prepay(_client(handler))


def test_query_non_object_amount():
    state = _reply(200, {"trade_state": "NOTPAY", "amount": [1]}).query("CM1")
    assert state == TradeState("NOTPAY", None, None)


def test_response_stale_timestamp_rejected():
    with pytest.raises(PayError):
        _prepay(_reply(200, {"prepay_id": "wx123"}, ts=int(time.time()) - 360))


# ---- mock client & factory ----


def _order_with_payment(db, status: str) -> Payment:
    user = User(openid="pay_mock_user")
    product = Product(
        name="mock 支付测试品", subtitle="", reward_desc="", category="暖心日用", kind="goods",
        price=0, image="", stock=5, featured=False, active=True, sort_order=99,
        cash_price=3990, max_deduct_cash=0,
    )
    db.add_all([user, product])
    db.flush()
    order = Order(
        user_id=user.id, product_id=product.id, quantity=1, unit_price=0, total_price=0,
        status="pending_payment", cash_total=3990, pay_amount=3990, out_trade_no="CMMOCK1",
    )
    db.add(order)
    db.flush()
    p = Payment(order_id=order.id, kind="pay", out_no="CMMOCK1", amount=3990, status=status)
    db.add(p)
    db.commit()
    return p


def test_mock_client(db):
    client = MockPayClient(db)
    assert client.prepay("CMMOCK1", "x", 3990, "openid", datetime.now(UTC)) == "mock_prepay_CMMOCK1"
    params = client.pay_params("mock_prepay_CMMOCK1")
    assert set(params) == {"timeStamp", "nonceStr", "package", "signType", "paySign"}
    assert client.query("CMMOCK1").state == "NOTPAY"  # no payment row yet

    p = _order_with_payment(db, "pending")
    assert client.query("CMMOCK1").state == "NOTPAY"
    p.status = "success"
    db.commit()
    state = client.query("CMMOCK1")
    assert state.state == "SUCCESS" and state.amount == 3990 and state.transaction_id

    assert client.close("CMMOCK1") is None
    assert client.refund("CMMOCK1", "RFMOCK1", 3990) == "SUCCESS"
    with pytest.raises(NotifyError):
        client.parse_notify({}, b"{}")


@pytest.fixture()
def pay_mode(monkeypatch):
    def set_mode(mode: str):
        monkeypatch.setenv("WECHAT_PAY_MODE", mode)
        # Startup refuses mock login next to live pay (docs/bugs.md #1).
        monkeypatch.setenv("WECHAT_MOCK_LOGIN", "false" if mode == "live" else "true")
        get_settings.cache_clear()

    yield set_mode
    monkeypatch.undo()
    get_settings.cache_clear()


def test_pay_client_for_modes(db, pay_mode):
    assert isinstance(pay.pay_client_for(db), MockPayClient)
    pay_mode("off")
    with pytest.raises(HTTPException) as e:
        pay.pay_client_for(db)
    assert e.value.status_code == 400 and e.value.detail == "现金支付暂未开通"


def test_from_settings_loads_key_files(tmp_path, monkeypatch, pay_mode):
    from cryptography.hazmat.primitives import serialization

    key_path = tmp_path / "apiclient_key.pem"
    key_path.write_bytes(
        MERCHANT_KEY.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    pub_path = tmp_path / "pub_key.pem"
    pub_path.write_bytes(
        PLATFORM_KEY.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    for k, v in {
        "WECHAT_APPID": APPID,
        "WECHAT_PAY_MCHID": MCHID,
        "WECHAT_PAY_APIV3_KEY": APIV3_KEY,
        "WECHAT_PAY_CERT_SERIAL": CERT_SERIAL,
        "WECHAT_PAY_PRIVATE_KEY_PATH": str(key_path),
        "WECHAT_PAY_PUBLIC_KEY_ID": PUBKEY_ID,
        "WECHAT_PAY_PUBLIC_KEY_PATH": str(pub_path),
        "WECHAT_PAY_NOTIFY_BASE": NOTIFY_BASE + "/",
    }.items():
        monkeypatch.setenv(k, v)
    pay_mode("live")
    pay._live_client.cache_clear()
    try:
        client = pay.pay_client_for(None)
        assert isinstance(client, WechatPayClient)
        assert pay.pay_client_for(None) is client  # cached per process
        headers, body = _notify(RESOURCE)
        assert client.parse_notify(headers, body) == RESOURCE
        params = client.pay_params("wx123")
        message = f"{APPID}\n{params['timeStamp']}\n{params['nonceStr']}\nprepay_id=wx123\n"
        _verify(MERCHANT_KEY.public_key(), params["paySign"], message)
    finally:
        pay._live_client.cache_clear()


def test_apiv3_key_length_checked():
    with pytest.raises(ValueError):
        WechatPayClient(
            mchid=MCHID, appid=APPID, cert_serial=CERT_SERIAL, private_key=MERCHANT_KEY,
            public_key_id=PUBKEY_ID, public_key=PLATFORM_KEY.public_key(), apiv3_key="short",
            notify_base=NOTIFY_BASE, http=httpx.Client(),
        )


def test_time_expire_naive_is_utc():
    # SQLite hands back naive datetimes; the project stores UTC.
    captured, client = _capture({"prepay_id": "wx123"})
    client.prepay("CM1", "x", 1, "o", datetime(2026, 12, 2, 2, 15))
    assert json.loads(captured[0].content)["time_expire"] == "2026-12-02T10:15:00+08:00"
