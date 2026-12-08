from app.models import Product
from app.storefront import OFFERS, REWARDS, seed_storefront
from tests.conftest import ADMIN, fund, login
from tests.test_shop import ADDRESS


def test_storefront_assortment_and_redemption(client, db):
    seed_storefront(db, initial_stock=2)
    route = "/api/v1/products?storefront=true"
    items = client.get(route).json()
    assert [p["name"] for p in items] == [row[0] for row in (*REWARDS, *OFFERS)]
    assert [p["price"] for p in items[:4]] == [1200, 1800, 2200, 3600]
    assert [p["list_price"] for p in items[4:]] == [8900, 12800, 15900, 5900, 13900, 7900]
    assert len(client.get(route + "&category=适老用品").json()) == 2
    user = login(client)
    body = {"product_id": items[0]["id"], "address": ADDRESS}
    assert client.post("/api/v1/orders", json=body).status_code == 401
    assert client.post("/api/v1/orders", headers=user, json=body).status_code == 400
    fund(client, user, 2480)
    selections = "/api/v1/shop/redemptions"
    select_item = selections + "/" + str(items[0]["id"])
    assert client.put(select_item).status_code == 401
    assert client.put(select_item, headers=user).is_success
    assert client.put(select_item, headers=user).is_success
    assert len(client.get(selections, headers=user).json()) == 1
    assert client.get("/api/v1/me", headers=user).json()["flower_balance"] == 2480
    assert client.delete(select_item, headers=user).is_success
    assert client.get(selections, headers=user).json() == []
    assert client.put(select_item, headers=user).is_success
    body.update(from_selection=True, expected_price=1199)
    assert client.post("/api/v1/orders", headers=user, json=body).status_code == 400
    body["expected_price"] = 1200
    order = client.post("/api/v1/orders", headers=user, json=body).json()
    assert order["total_price"] == 1200
    assert client.get(selections, headers=user).json() == []
    assert client.post("/api/v1/orders", headers=user, json=body).status_code == 400
    assert client.get("/api/v1/me", headers=user).json()["flower_balance"] == 1280
    seed_storefront(db, initial_stock=20)
    assert client.get(route).json()[0]["stock"] == 1
    patch = "/api/v1/admin/products/" + str(items[0]["id"])
    assert client.patch(patch, headers=ADMIN, json={"active": False}).is_success
    assert len(client.get(route).json()) == 9


def test_storefront_quote_and_order_apply_same_ceiling(client, db):
    seed_storefront(db, initial_stock=2)
    rice = client.get("/api/v1/products?storefront=true&category=精选好物").json()[0]
    patch = "/api/v1/admin/products/" + str(rice["id"])
    assert client.patch(patch, headers=ADMIN, json={"max_deduct_cash": 1181}).status_code == 400
    assert client.patch(patch, headers=ADMIN, json={"list_price": 5800}).status_code == 400
    # Old or imported data must obey the ceiling even if its stored cap is higher.
    db.get(Product, rice["id"]).max_deduct_cash = 4000
    db.commit()
    user = login(client)
    fund(client, user, 2480)
    body = {"product_id": rice["id"], "use_flowers": True}
    quote = client.post("/api/v1/orders/quote", headers=user, json=body).json()
    assert (quote["deduct_flowers"], quote["deduct_cash"], quote["pay_amount"]) == (1180, 1180, 4720)
    order = client.post("/api/v1/orders", headers=user, json={**body, "address": ADDRESS}).json()
    assert order["deduct_cash"] == quote["deduct_cash"] and order["pay_amount"] == quote["pay_amount"]
