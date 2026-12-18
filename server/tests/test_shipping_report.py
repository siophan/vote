"""发货信息上报：小程序「发货信息管理服务」upload_shipping_info."""

import json
from datetime import datetime

import httpx
import pytest

from app.config import get_settings
from app.models import Order, Product
from app.services import shipping
from app.wechat import MiniApi, MiniApiError
from tests.conftest import ADMIN, login
from tests.test_cash_refund import _order, _paid
from tests.test_cash_shop import cash_product
from tests.test_shop import ADDRESS

API = "/api/v1"
MCHID = "1900000109"
APPID = "wxtestappid"


class FakeApi:
    """Records upload_shipping_info payloads; `error` makes the next calls raise it."""

    def __init__(self):
        self.calls: list[dict] = []
        self.error: Exception | None = None

    def upload_shipping_info(self, payload: dict) -> None:
        self.calls.append(payload)
        if self.error is not None:
            raise self.error


@pytest.fixture()
def report(monkeypatch):
    """Reporting on, with a fake mini-program API behind it."""
    monkeypatch.setenv("WECHAT_PAY_MCHID", MCHID)
    get_settings.cache_clear()
    fake = FakeApi()
    monkeypatch.setattr(shipping, "reporting_enabled", lambda: True)
    monkeypatch.setattr(shipping, "mini_api", lambda: fake)
    yield fake
    monkeypatch.undo()
    get_settings.cache_clear()


def _ship(client, order_id, **body):
    return client.post(f"{API}/admin/orders/{order_id}/ship", json=body, headers=ADMIN)


def _admin_order(client, order_id, status="shipped") -> dict:
    items = client.get(f"{API}/admin/orders", params={"status": status}, headers=ADMIN).json()["items"]
    return next(i for i in items if i["id"] == order_id)


def _charity_cash_product(db) -> Product:
    p = cash_product(db, name="测试爱心餐", cash_price=1000, max_deduct_cash=0)
    p.kind = "charity"
    db.commit()
    return p


# ---------- MiniApi (access token + calls) ----------


def _api(handler) -> MiniApi:
    return MiniApi(APPID, "secret", http=httpx.Client(transport=httpx.MockTransport(handler)))


def test_mini_api_caches_stable_token_and_uploads():
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path == "/cgi-bin/stable_token":
            return httpx.Response(200, json={"access_token": "TOKEN1", "expires_in": 7200})
        return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})

    api = _api(handler)
    api.upload_shipping_info({"a": 1})
    api.upload_shipping_info({"a": 2})
    token_reqs = [r for r in seen if r.url.path == "/cgi-bin/stable_token"]
    assert len(token_reqs) == 1
    body = json.loads(token_reqs[0].content)
    assert body == {"grant_type": "client_credential", "appid": APPID, "secret": "secret", "force_refresh": False}
    uploads = [r for r in seen if r.url.path == "/wxa/sec/order/upload_shipping_info"]
    assert [r.url.params["access_token"] for r in uploads] == ["TOKEN1", "TOKEN1"]
    assert json.loads(uploads[1].content) == {"a": 2}


def test_mini_api_refreshes_token_once_when_rejected():
    tokens = iter(["OLD", "NEW"])
    forced: list[bool] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/cgi-bin/stable_token":
            forced.append(json.loads(req.content)["force_refresh"])
            return httpx.Response(200, json={"access_token": next(tokens), "expires_in": 7200})
        if req.url.params["access_token"] == "OLD":
            return httpx.Response(200, json={"errcode": 40001, "errmsg": "invalid credential"})
        return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})

    _api(handler).upload_shipping_info({})
    assert forced == [False, True]


def test_mini_api_raises_errcode():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/cgi-bin/stable_token":
            return httpx.Response(200, json={"access_token": "T", "expires_in": 7200})
        return httpx.Response(200, json={"errcode": 10060001, "errmsg": "支付单不存在"})

    with pytest.raises(MiniApiError) as exc:
        _api(handler).upload_shipping_info({})
    assert exc.value.errcode == 10060001 and "10060001" in str(exc.value)


def test_mini_api_token_error_raises():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"errcode": 40125, "errmsg": "invalid appsecret"})

    with pytest.raises(MiniApiError) as exc:
        _api(handler).upload_shipping_info({})
    assert exc.value.errcode == 40125


# ---------- when reporting is on ----------


def test_reporting_enabled_needs_real_pay_and_credentials(monkeypatch):
    # A real WECHAT_SECRET rules out mock login at startup (docs/bugs.md #1).
    monkeypatch.setenv("WECHAT_MOCK_LOGIN", "false")
    def enabled(**env) -> bool:
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()
        return shipping.reporting_enabled()

    try:
        assert enabled(WECHAT_APPID=APPID, WECHAT_SECRET="s", WECHAT_PAY_MCHID=MCHID) is False  # mock mode
        assert enabled(WECHAT_PAY_MODE="off") is True
        assert enabled(WECHAT_SECRET="") is False
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


# ---------- ship validation ----------


def test_cash_goods_express_needs_company_and_tracking(client, db):
    _, _, o = _paid(client, db)
    r = _ship(client, o["id"], tracking_no="SF123")
    assert r.status_code == 400 and "快递公司" in r.json()["detail"]
    r = _ship(client, o["id"], express_company="SF")
    assert r.status_code == 400 and "快递单号" in r.json()["detail"]
    r = _ship(client, o["id"], express_company="NOPE", tracking_no="1")
    assert r.status_code == 400 and "快递公司" in r.json()["detail"]
    r = _ship(client, o["id"], logistics_type=3)
    assert r.status_code == 400
    assert _order(db, o["id"]).status == "pending_shipment"


def test_cash_goods_pickup_without_tracking(client, db):
    _, _, o = _paid(client, db)
    r = _ship(client, o["id"], logistics_type=4)
    assert r.status_code == 200, r.text
    order = _order(db, o["id"])
    assert (order.status, order.logistics_type, order.express_company, order.tracking_no) == ("shipped", 4, None, None)


def test_cash_charity_ships_as_virtual(client, db):
    _, _, o = _paid(client, db, p=_charity_cash_product(db))
    r = _ship(client, o["id"])
    assert r.status_code == 200, r.text
    assert _order(db, o["id"]).logistics_type == 3


def test_flower_order_ship_unchanged(client, db):
    h = login(client)
    from tests.conftest import fund

    fund(client, h, 1000)
    o = client.post(f"{API}/orders", json={"product_id": 1, "quantity": 1, "address": ADDRESS}, headers=h).json()
    r = _ship(client, o["id"])
    assert r.status_code == 200, r.text
    order = _order(db, o["id"])
    assert order.status == "shipped" and order.logistics_type is None


def test_express_companies_endpoint(client):
    r = client.get(f"{API}/admin/express-companies", headers=ADMIN)
    assert r.status_code == 200
    assert {"code": "SF", "name": "顺丰速运"} in r.json()


# ---------- reporting ----------


def test_ship_reports_express(client, db, report):
    _, _, o = _paid(client, db)
    r = _ship(client, o["id"], express_company="SF", tracking_no=" SF1234567890 ")
    assert r.status_code == 200, r.text
    order: Order = _order(db, o["id"])
    assert order.shipping_reported is True and order.shipping_report_error is None
    [payload] = report.calls
    upload_time = payload.pop("upload_time")
    assert datetime.fromisoformat(upload_time).utcoffset().total_seconds() == 8 * 3600
    assert payload == {
        "order_key": {"order_number_type": 1, "mchid": MCHID, "out_trade_no": order.out_trade_no},
        "logistics_type": 1,
        "delivery_mode": 1,
        "shipping_list": [{
            "tracking_no": "SF1234567890",
            "express_company": "SF",
            "item_desc": "测试暖腰带*1",
            "contact": {"receiver_contact": "138****0000"},
        }],
        "payer": {"openid": "user_a"},
    }


def test_ship_reports_virtual_charity(client, db, report):
    _, _, o = _paid(client, db, p=_charity_cash_product(db))
    assert _ship(client, o["id"]).status_code == 200
    [payload] = report.calls
    assert payload["logistics_type"] == 3
    assert payload["shipping_list"] == [{"item_desc": "测试爱心餐*1"}]
    assert _order(db, o["id"]).shipping_reported is True


def test_report_failure_keeps_shipment_and_can_retry(client, db, report):
    _, _, o = _paid(client, db)
    report.error = MiniApiError("10060001 支付单不存在", 10060001)
    r = _ship(client, o["id"], express_company="ZTO", tracking_no="Z1")
    assert r.status_code == 200, r.text
    order = _order(db, o["id"])
    assert order.status == "shipped" and order.shipping_reported is False
    assert "10060001" in order.shipping_report_error

    admin = _admin_order(client, o["id"])
    assert admin["shipping_report_needed"] is True and "10060001" in admin["shipping_report_error"]
    assert (admin["logistics_type"], admin["express_company"]) == (1, "ZTO")

    report.error = None
    r = client.post(f"{API}/admin/orders/{o['id']}/report-shipping", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["shipping_reported"] is True and r.json()["shipping_report_needed"] is False
    assert len(report.calls) == 2 and report.calls[0]["shipping_list"] == report.calls[1]["shipping_list"]


def test_network_error_is_recorded(client, db, report):
    _, _, o = _paid(client, db)
    report.error = httpx.ConnectTimeout("timed out")
    assert _ship(client, o["id"], express_company="SF", tracking_no="1").status_code == 200
    order = _order(db, o["id"])
    assert order.shipping_reported is False and order.shipping_report_error


@pytest.mark.parametrize("errcode", [10060002, 10060003, 10060023])
def test_already_shipped_counts_as_reported(client, db, report, errcode):
    _, _, o = _paid(client, db)
    report.error = MiniApiError(f"{errcode} x", errcode)
    _ship(client, o["id"], express_company="SF", tracking_no="1")
    assert _order(db, o["id"]).shipping_reported is True


def test_report_again_when_already_reported_is_noop(client, db, report):
    _, _, o = _paid(client, db)
    _ship(client, o["id"], express_company="SF", tracking_no="1")
    r = client.post(f"{API}/admin/orders/{o['id']}/report-shipping", headers=ADMIN)
    assert r.status_code == 200 and len(report.calls) == 1


def test_report_rejects_unshipped_order(client, db, report):
    _, _, o = _paid(client, db)
    r = client.post(f"{API}/admin/orders/{o['id']}/report-shipping", headers=ADMIN)
    assert r.status_code == 400 and report.calls == []


def test_no_report_when_disabled(client, db, monkeypatch):
    fake = FakeApi()
    monkeypatch.setattr(shipping, "mini_api", lambda: fake)
    _, _, o = _paid(client, db)
    assert _ship(client, o["id"], express_company="SF", tracking_no="1").status_code == 200
    assert fake.calls == []
    admin = _admin_order(client, o["id"])
    assert admin["shipping_reported"] is False and admin["shipping_report_needed"] is False
    r = client.post(f"{API}/admin/orders/{o['id']}/report-shipping", headers=ADMIN)
    assert r.status_code == 400


def test_flower_order_never_reported(client, db, report):
    h = login(client)
    from tests.conftest import fund

    fund(client, h, 1000)
    o = client.post(f"{API}/orders", json={"product_id": 1, "quantity": 1, "address": ADDRESS}, headers=h).json()
    assert _ship(client, o["id"], tracking_no="X").status_code == 200
    assert report.calls == []
    assert _admin_order(client, o["id"])["shipping_report_needed"] is False


@pytest.mark.parametrize(("phone", "masked"), [
    ("13800000000", "138****0000"), ("+86 138-0000-1234", "+86****1234"), ("1234", "1234"), ("", None),
])
def test_mask_phone(phone, masked):
    assert shipping.mask_phone(phone) == masked
