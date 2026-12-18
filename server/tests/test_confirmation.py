from concurrent.futures import ThreadPoolExecutor

import pytest

from app.config import get_settings
from app.models import FlowerLedger, Order, Product, YanggeReservation, YanggeWork
from tests.conftest import ADMIN, balance, cash_quote, fund, login
from tests.test_cash_shop import cash_product
from tests.test_shop import ADDRESS
from tests.test_yangge import APPROVE, BASE, ENTRY, OPS, setup

ORDERS = "/api/v1/orders"


@pytest.fixture()
def strict(monkeypatch):
    """Old mini-program builds are no longer accepted."""
    monkeypatch.setattr(get_settings(), "LEGACY_ORDER_CLIENTS", False)


def charity_request(client, h):
    fund(client, h, 3000)
    p = client.get("/api/v1/products?charity=true").json()[0]
    return {"product_id": p["id"], "expected_price": p["price"], "request_id": "donation-123"}


def test_charity_price_and_retry(client, db, strict):
    h = login(client)
    body = charity_request(client, h)
    pid = body["product_id"]
    p = db.get(Product, pid)
    original = p.stock
    assert client.post(ORDERS, headers=h, json={"product_id": pid}).status_code == 400
    p.price += 10
    db.commit()
    assert client.post(ORDERS, headers=h, json=body).status_code == 409
    assert balance(client, h) == 3000 and not db.query(Order).count()
    body["expected_price"] += 10
    first = client.post(ORDERS, headers=h, json=body).json()
    assert first["status"] == "completed"
    assert client.post(ORDERS, headers=h, json=body).json()["id"] == first["id"]
    assert client.post(ORDERS, headers=h, json=dict(body, quantity=2)).status_code == 400
    db.expire_all()
    assert p.stock == original - 1 and balance(client, h) == 3000 - body["expected_price"]
    again = client.post(ORDERS, headers=h, json=dict(body, request_id="donation-456")).json()
    assert again["id"] != first["id"]


def test_concurrent_charity_retry(client, db):
    if db.bind.dialect.name != "postgresql":
        pytest.skip("requires PostgreSQL row locks")
    h = login(client)
    body = charity_request(client, h)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: client.post(ORDERS, headers=h, json=body).json()["id"], range(2)))
    assert results[0] == results[1]
    assert db.query(Order).count() == db.query(FlowerLedger).filter_by(reason="redeem").count() == 1
    assert balance(client, h) == 3000 - body["expected_price"]


def test_cash_quote_must_match(client, db, strict):
    h = login(client)
    fund(client, h, 2000)
    p = cash_product(db)
    body = {"product_id": p.id, "address": ADDRESS}
    assert client.post(ORDERS, headers=h, json=body).status_code == 400
    body["expected_quote"] = cash_quote(client, h, p.id)
    p.cash_price += 1000
    db.commit()
    assert client.post(ORDERS, headers=h, json=body).status_code == 409
    body["expected_quote"] = cash_quote(client, h, p.id)
    p.max_deduct_cash -= 100
    db.commit()
    assert client.post(ORDERS, headers=h, json=body).status_code == 409
    db.expire_all()
    assert p.stock == 10 and balance(client, h) == 2000 and not db.query(Order).count()
    body["expected_quote"] = cash_quote(client, h, p.id)
    order = client.post(ORDERS, headers=h, json=body).json()
    assert order["pay_amount"] == body["expected_quote"]["pay_amount"]


def test_deleted_account_no_campaign_residue(client, db):
    h = login(client)
    setup(client)
    assert client.put(BASE + "/reservations/2", headers=h).status_code == 200
    wid = client.post(BASE + "/works", headers=h, json=ENTRY).json()["id"]
    path = f"{OPS}/works/{wid}"
    assert client.post(path + "/review", headers=ADMIN, json=APPROVE).status_code == 200
    assert client.delete("/api/v1/me", headers=h).status_code == 200
    work = db.get(YanggeWork, wid)
    assert not any((work.feed_token, work.video_url, work.title, work.reason, work.cover))
    assert not db.query(YanggeReservation).count()
    assert not client.get(OPS + "/works", headers=ADMIN).json()["items"]
    assert not client.get(OPS, headers=ADMIN).json()["reservations"]
    setup(client, days=1)


def test_legacy_clients_still_order_during_transition(client, db):
    h = login(client)
    body = charity_request(client, h)
    pid = body["product_id"]
    price = db.get(Product, pid).price
    legacy = client.post(ORDERS, headers=h, json={"product_id": pid, "quantity": 1})
    assert legacy.status_code == 200 and legacy.json()["status"] == "completed"
    assert balance(client, h) == 3000 - price
    # A half-new request (one confirmation field without the other) is still refused.
    half = client.post(ORDERS, headers=h, json={"product_id": pid, "request_id": "donation-789"})
    assert half.status_code == 400

    p = cash_product(db)
    cash = client.post(ORDERS, headers=h, json={"product_id": p.id, "address": ADDRESS})
    assert cash.status_code == 200, cash.text
    assert cash.json()["status"] == "pending_payment"
