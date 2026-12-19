import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models import Product
from app.services.pricing import set_flower_rate
from tests.conftest import fund, login

API = "/api/v1"


def cash_product(db, name="测试暖腰带", cash_price=3990, max_deduct_cash=1500, stock=10) -> Product:
    p = Product(
        name=name, subtitle="", reward_desc="", category="暖心日用", kind="goods", price=0,
        image="", stock=stock, featured=False, active=True, sort_order=99,
        cash_price=cash_price, max_deduct_cash=max_deduct_cash,
    )
    db.add(p)
    db.commit()
    return p


@pytest.fixture()
def off_mode(monkeypatch):
    monkeypatch.setenv("WECHAT_PAY_MODE", "off")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


def test_products_include_cash_fields(client, db):
    cash_product(db)
    items = client.get(f"{API}/products").json()
    p = next(i for i in items if i["name"] == "测试暖腰带")
    assert p["cash_price"] == 3990 and p["max_deduct_cash"] == 1500


def test_off_mode_lists_cash_products_but_blocks_buying(client, db, off_mode):
    p = cash_product(db)
    names = [i["name"] for i in client.get(f"{API}/products").json()]
    assert "测试暖腰带" in names and "艾草暖腰带" in names
    assert client.get(f"{API}/shop/config").json()["cash_pay_enabled"] is False
    h = login(client)
    r = client.post(f"{API}/orders/quote", json={"product_id": p.id}, headers=h)
    assert r.status_code == 400 and r.json()["detail"] == "现金支付暂未开通"


def test_shop_config(client, db):
    assert client.get(f"{API}/shop/config").json() == {"flower_rate": 100, "cash_pay_enabled": True}
    set_flower_rate(db, 200)
    db.commit()
    assert client.get(f"{API}/shop/config").json() == {"flower_rate": 200, "cash_pay_enabled": True}


def test_quote_endpoint(client, db):
    p = cash_product(db)
    h = login(client)
    fund(client, h, 2300)
    r = client.post(f"{API}/orders/quote", json={"product_id": p.id}, headers=h)
    assert r.status_code == 200
    assert r.json() == {
        "buyer_id": client.get(f"{API}/me", headers=h).json()["id"],
        "cash_total": 3990, "deduct_cash": 1500, "deduct_flowers": 1500,
        "pay_amount": 2490, "flower_balance": 2300, "flower_rate": 100,
    }
    r = client.post(f"{API}/orders/quote", json={"product_id": p.id, "use_flowers": False}, headers=h)
    assert r.json()["pay_amount"] == 3990 and r.json()["deduct_flowers"] == 0


def test_quote_rejects_flower_product(client, db):
    belt = db.scalars(select(Product).where(Product.name == "艾草暖腰带")).one()
    h = login(client)
    r = client.post(f"{API}/orders/quote", json={"product_id": belt.id}, headers=h)
    assert r.status_code == 404 and r.json()["detail"] == "商品不存在"
