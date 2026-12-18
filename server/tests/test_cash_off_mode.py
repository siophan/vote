"""WECHAT_PAY_MODE=off stops new cash sales only. With the merchant config complete, the
live client still settles existing orders: notifies, closing, cancel and refunds."""

import logging

import pytest
from fastapi.testclient import TestClient

from app import jobs, pay
from app.config import MERCHANT_KEYS, get_settings
from app.pay.mock import MockPayClient
from app.services.payments import close_expired
from tests.conftest import balance
from tests.test_cash_close import FakePay, _expire, _order, _placed, _use
from tests.test_pay_notify import NOTIFY, _post, resource_for, signed_notify
from tests.test_shop import ADDRESS
from tests.test_wechat_pay_client import APPID, MCHID, _capture

API = "/api/v1"


def _set_mode(monkeypatch, mode: str, merchant: bool):
    for k in MERCHANT_KEYS:
        monkeypatch.setenv(k, "x" if merchant else "")
    monkeypatch.setenv("WECHAT_APPID", APPID if merchant else "")
    monkeypatch.setenv("WECHAT_PAY_MCHID", MCHID if merchant else "")
    monkeypatch.setenv("WECHAT_PAY_MODE", mode)
    # Startup refuses mock login next to live pay (docs/bugs.md #1).
    monkeypatch.setenv("WECHAT_MOCK_LOGIN", "false" if mode == "live" else "true")
    get_settings.cache_clear()


@pytest.fixture()
def drain_mode(monkeypatch):
    """Switch to off (with merchant config) once the test has set things up in mock mode."""

    def switch(live_client=None):
        _set_mode(monkeypatch, "off", merchant=True)
        if live_client is not None:
            monkeypatch.setattr(pay, "_live_client", lambda: live_client)

    yield switch
    monkeypatch.undo()
    get_settings.cache_clear()


def test_off_with_merchant_config_uses_live_client(db, drain_mode):
    sentinel = object()
    drain_mode(sentinel)
    assert get_settings().merchant_configured
    assert pay.pay_available() and pay.pay_client_for(db) is sentinel


def test_off_without_merchant_config_has_no_client(db, monkeypatch):
    _set_mode(monkeypatch, "off", merchant=False)
    try:
        assert not pay.pay_available()
        assert close_expired(db) == 0
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_off_mode_still_processes_notify_for_existing_orders(client, db, drain_mode):
    _, h, o = _placed(client, db)
    _, live = _capture(None)
    drain_mode(live)
    r = _post(client, *signed_notify({}, resource_for(o, db)))
    assert r.status_code == 204, r.text
    assert _order(db, o["id"]).status == "pending_shipment"


def test_off_mode_still_closes_expired_orders(client, db, drain_mode, session_factory, monkeypatch):
    p, h, o = _placed(client, db)
    _expire(db, o["id"])
    drain_mode()
    fake = _use(monkeypatch, FakePay())
    monkeypatch.setattr(jobs, "SessionLocal", session_factory)
    assert jobs.main(["close-expired"]) == 0
    assert _order(db, o["id"]).status == "closed"
    assert [c[0] for c in fake.calls] == ["query", "close"]
    assert balance(client, h) == 2300


def test_off_mode_still_refunds_and_cancels(client, db, drain_mode, monkeypatch):
    _, h, o = _placed(client, db)
    assert client.post(f"{API}/pay/mock/{o['id']}/succeed", headers=h).status_code == 200
    drain_mode()
    monkeypatch.setattr(pay, "pay_client_for", lambda db: MockPayClient(db))
    r = client.post(f"{API}/orders/{o['id']}/cancel", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "refunded"


def test_off_mode_with_merchant_config_takes_no_new_sales(client, db, drain_mode):
    p, h, o = _placed(client, db)
    drain_mode(object())
    names = [i["name"] for i in client.get(f"{API}/products").json()]
    assert p.name in names
    assert client.get(f"{API}/shop/config").json()["cash_pay_enabled"] is False
    r = client.post(f"{API}/orders", json={"product_id": p.id, "quantity": 1, "address": ADDRESS}, headers=h)
    assert r.status_code == 400 and r.json()["detail"] == "现金支付暂未开通"
    r = client.post(f"{API}/orders/{o['id']}/pay", headers=h)
    assert r.status_code == 400 and r.json()["detail"] == "现金支付暂未开通"


def test_notify_returns_500_json_when_client_unavailable(client, db, monkeypatch):
    def boom(db):
        raise FileNotFoundError("apiclient_key.pem")

    monkeypatch.setattr(pay, "pay_client_for", boom)
    r = client.post(NOTIFY, content=b"{}")
    assert r.status_code == 500 and r.json() == {"code": "FAIL", "message": "系统错误"}
    r = client.post(f"{API}/pay/wechat/refund-notify", content=b"{}")
    assert r.status_code == 500 and r.json() == {"code": "FAIL", "message": "系统错误"}


def test_off_mode_broken_keys_still_start(monkeypatch, tmp_path, caplog):
    from app.main import create_app

    _set_mode(monkeypatch, "off", merchant=True)
    monkeypatch.setenv("WECHAT_PAY_PRIVATE_KEY_PATH", str(tmp_path / "missing.pem"))
    get_settings.cache_clear()
    pay._live_client.cache_clear()
    try:
        with TestClient(create_app()) as c:
            assert c.get(f"{API}/health").status_code == 200
        errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert any("failed to load in off mode" in r.getMessage() for r in errors)
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        pay._live_client.cache_clear()


def test_live_misconfig_fails_at_startup(monkeypatch, tmp_path):
    from app.main import create_app

    _set_mode(monkeypatch, "live", merchant=True)
    monkeypatch.setenv("WECHAT_PAY_PRIVATE_KEY_PATH", str(tmp_path / "missing.pem"))
    get_settings.cache_clear()
    pay._live_client.cache_clear()
    try:
        with pytest.raises(FileNotFoundError):
            with TestClient(create_app()):
                pass
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        pay._live_client.cache_clear()
