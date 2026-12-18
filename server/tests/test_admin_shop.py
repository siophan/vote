from io import BytesIO

from PIL import Image

from app.models import Order
from tests.conftest import cash_quote, ADMIN, fund, login
from tests.test_cash_shop import cash_product
from tests.test_shop import ADDRESS

API = "/api/v1"

NEW = {
    "name": "新暖手宝", "subtitle": "s", "reward_desc": "r", "category": "暖心日用", "kind": "goods",
    "price": 0, "cash_price": 5900, "max_deduct_cash": 2000, "stock": 5, "featured": False,
    "active": True, "sort_order": 3, "image": "",
}


def _post(client, **over):
    return client.post(f"{API}/admin/products", json={**NEW, **over}, headers=ADMIN)


def _public_names(client):
    return [p["name"] for p in client.get(f"{API}/products").json()]


def test_admin_create_cash_product(client):
    r = _post(client)
    assert r.status_code in (200, 201), r.text
    body = r.json()
    assert body["cash_price"] == 5900 and body["active"] is True and body["sort_order"] == 3
    assert "新暖手宝" in _public_names(client)


def test_admin_photo_and_catalogue_filters(client, tmp_path, monkeypatch):
    monkeypatch.setattr("app.routers.admin_shop.UPLOADS_DIR", tmp_path)
    url = f"{API}/admin/products/image"
    photo = BytesIO()
    Image.new("RGB", (400, 300), "green").save(photo, "PNG")
    files = {"file": ("cover.png", photo.getvalue(), "image/png")}
    assert client.post(url, files=files).status_code == 401
    assert client.post(url, files={"file": ("fake.png", b"invalid", "image/png")}, headers=ADMIN).status_code == 400
    result = client.post(url, files=files, headers=ADMIN)
    assert result.status_code == 200
    key = result.json()["image"]
    path = key.removeprefix("upload:")
    with Image.open(tmp_path / path) as saved:
        assert saved.format == "WEBP" and saved.size == (400, 300)
    item = _post(client, category="适老用品", image=key).json()
    assert item["image"] == key
    listed = client.get(f"{API}/products", params={"category": "适老用品"}).json()
    assert any(p["id"] == item["id"] and p["image_url"] == f"http://assets.test/static/uploads/{path}" for p in listed)
    for mode, total in [("cash", 1), ("flower", 0)]:
        params = {"mode": mode, "q": NEW["name"]}
        assert client.get(f"{API}/admin/products", params=params, headers=ADMIN).json()["total"] == total


def test_admin_product_validation(client, db):
    r = _post(client, max_deduct_cash=5900)
    assert r.status_code == 400 and r.json()["detail"] == "抵扣上限必须小于现金价"
    r = _post(client, kind="charity")
    assert r.status_code == 400 and r.json()["detail"] == "商品价格设置不正确"
    r = _post(client, price=10)  # cash product must have price 0
    assert r.status_code == 400 and r.json()["detail"] == "商品价格设置不正确"
    for kind in ("foo", "Goods"):
        r = _post(client, kind=kind)
        assert r.status_code == 400 and r.json()["detail"] == "商品类型不正确", kind
    assert _post(client).status_code in (200, 201)
    r = _post(client)
    assert r.status_code == 400 and r.json()["detail"] == "商品名称已存在"
    # flower-only product: needs price > 0 and no cash fields
    r = _post(client, name="纯花", cash_price=0, max_deduct_cash=0, price=0)
    assert r.status_code == 400 and r.json()["detail"] == "商品价格设置不正确"
    r = _post(client, name="纯花", cash_price=0, max_deduct_cash=10, price=100)
    assert r.status_code == 400 and r.json()["detail"] == "商品价格设置不正确"
    assert _post(client, name="纯花", cash_price=0, max_deduct_cash=0, price=100).status_code in (200, 201)
    # patch is validated against the merged result and keeps name unique
    pid = _post(client, name="另一个").json()["id"]
    r = client.patch(f"{API}/admin/products/{pid}", json={"max_deduct_cash": 9999}, headers=ADMIN)
    assert r.status_code == 400 and r.json()["detail"] == "抵扣上限必须小于现金价"
    r = client.patch(f"{API}/admin/products/{pid}", json={"name": "纯花"}, headers=ADMIN)
    assert r.status_code == 400 and r.json()["detail"] == "商品名称已存在"
    r = client.patch(f"{API}/admin/products/{pid}", json={"name": "另一个"}, headers=ADMIN)
    assert r.status_code == 200
    assert client.patch(f"{API}/admin/products/9999", json={"stock": 1}, headers=ADMIN).status_code == 404


def test_admin_patch_deactivate(client, db):
    p = cash_product(db)
    assert "测试暖腰带" in _public_names(client)
    r = client.patch(f"{API}/admin/products/{p.id}", json={"active": False}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["active"] is False
    assert "测试暖腰带" not in _public_names(client)
    r = client.get(f"{API}/admin/products", params={"q": "测试暖腰"}, headers=ADMIN)
    assert r.json()["total"] == 1 and r.json()["items"][0]["id"] == p.id


def test_admin_settings_rate(client, db):
    p = cash_product(db)
    h = login(client)
    assert client.get(f"{API}/admin/settings", headers=ADMIN).json() == {"flower_rate": 100}
    old = client.post(f"{API}/orders", headers=h, json={"product_id": p.id, "quantity": 1, "address": ADDRESS,
        "expected_quote": cash_quote(client, h, p.id)}).json()
    r = client.put(f"{API}/admin/settings", json={"flower_rate": 250}, headers=ADMIN)
    assert r.status_code == 200 and r.json() == {"flower_rate": 250}
    assert client.get(f"{API}/admin/settings", headers=ADMIN).json() == {"flower_rate": 250}
    h2 = login(client, "user_b")
    new = client.post(f"{API}/orders", headers=h2, json={"product_id": p.id, "quantity": 1, "address": ADDRESS,
        "expected_quote": cash_quote(client, h2, p.id)}).json()
    db.expire_all()
    assert db.get(Order, new["id"]).flower_rate == 250
    assert db.get(Order, old["id"]).flower_rate == 100
    for bad in (0, 10001):
        r = client.put(f"{API}/admin/settings", json={"flower_rate": bad}, headers=ADMIN)
        assert r.status_code == 400 and r.json()["detail"] == "汇率需在 1–10000 之间"


def test_admin_orders_payment_info(client, db):
    p = cash_product(db)
    h = login(client)
    fund(client, h, 2000)
    o = client.post(f"{API}/orders", headers=h, json={"product_id": p.id, "quantity": 1, "address": ADDRESS,
        "expected_quote": cash_quote(client, h, p.id)}).json()
    r = client.get(f"{API}/admin/orders", params={"status": "pending_payment"}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["total"] == 1
    row = r.json()["items"][0]
    assert row["id"] == o["id"] and row["out_trade_no"]
    assert row["transaction_id"] is None
    assert len(row["payments"]) == 1
    pay = row["payments"][0]
    assert pay["kind"] == "pay" and pay["out_no"] == row["out_trade_no"] and pay["status"] == "pending"
    assert pay["amount"] == o["pay_amount"] and pay["wx_id"] is None and pay["created_at"]
    for s in ("closed", "refunding", "refunded"):
        assert client.get(f"{API}/admin/orders", params={"status": s}, headers=ADMIN).json()["total"] == 0


def test_admin_shop_requires_admin(client):
    assert client.get(f"{API}/admin/products").status_code == 401
    assert client.post(f"{API}/admin/products", json=NEW).status_code == 401
    assert client.patch(f"{API}/admin/products/1", json={}).status_code == 401
    assert client.get(f"{API}/admin/settings").status_code == 401
    assert client.put(f"{API}/admin/settings", json={"flower_rate": 100}).status_code == 401


def test_admin_edit_does_not_revert_stock_sold_meanwhile(client, db):
    """The edit form loads `stock`; an order placed while it is open must not be undone by
    saving it. A stock edit carries the value the operator saw (`stock_was`) and is refused
    if orders moved the stock since; other edits leave stock alone."""
    from sqlalchemy import select

    from app.models import Product
    from tests.test_cash_orders import _stock

    p = db.scalar(select(Product).where(Product.kind == "goods", Product.cash_price == 0,
                                        Product.active.is_(True)))
    shown = p.stock
    h = login(client)
    fund(client, h, p.price)
    assert client.post(API + "/orders", headers=h, json={"product_id": p.id, "address": ADDRESS}).status_code == 200
    assert _stock(db, p.id) == shown - 1

    # the operator retyped stock from the stale form: refused, nothing saved
    r = client.patch(f"{API}/admin/products/{p.id}", headers=ADMIN,
                     json={"subtitle": "改一下描述", "stock": shown + 5, "stock_was": shown})
    assert r.status_code == 409
    assert r.json()["detail"] == f"库存已被订单改动（现为 {shown - 1}），请刷新后再改"
    assert _stock(db, p.id) == shown - 1
    assert db.get(Product, p.id).subtitle != "改一下描述"

    # an edit that does not touch stock keeps the live value
    r = client.patch(f"{API}/admin/products/{p.id}", headers=ADMIN, json={"subtitle": "改一下描述"})
    assert r.status_code == 200 and r.json()["stock"] == shown - 1

    # a stock edit made against the current value goes through
    r = client.patch(f"{API}/admin/products/{p.id}", headers=ADMIN,
                     json={"stock": shown + 5, "stock_was": shown - 1})
    assert r.status_code == 200 and r.json()["stock"] == shown + 5

    # `stock` alone (no `stock_was`) still sets it outright, for other callers
    r = client.patch(f"{API}/admin/products/{p.id}", headers=ADMIN, json={"stock": 7})
    assert r.status_code == 200 and r.json()["stock"] == 7
