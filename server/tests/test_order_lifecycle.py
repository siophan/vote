from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile

from app.models import Order, Product, User, utcnow
from app.services import after_sales, orders, payments
from app.services.users import delete_account
from tests.conftest import ADMIN, fund, login
from tests.test_cash_close import _pay_row, _placed
from tests.test_cash_refund import _paid, _place
from tests.test_cash_shop import cash_product
from tests.test_confirmation import charity_request
from tests.test_shop import ADDRESS

API = "/api/v1"


def test_deletion_committed_between_authentication_and_order_lock(client, db, session_factory, monkeypatch):
    h = login(client)
    fund(client, h, 10000)
    uid = client.get(API + "/me", headers=h).json()["id"]
    product = db.query(Product).filter_by(kind="goods", cash_price=0, active=True).first()
    product.storefront = True
    db.commit()
    stock = product.stock
    assert client.put(f"{API}/shop/redemptions/{product.id}", headers=h).is_success
    lock = orders.lock_user

    def delete_before_lock(session, user_id):
        # Reproduce the losing checkout deterministically, with a separate transaction.
        with session_factory() as other:
            delete_account(other, user_id)
        return lock(session, user_id)

    monkeypatch.setattr(orders, "lock_user", delete_before_lock)
    data = dict(product_id=product.id, address=ADDRESS, from_selection=True, expected_price=product.price)
    assert client.post(API + "/orders", headers=h, json=data).status_code == 401
    db.expire_all()
    user = db.get(User, uid)
    assert user.deleted_at and user.flower_balance == 10000
    assert product.stock == stock and not db.query(Order).count()


def test_completed_donation_cannot_become_refundable(client, db):
    h = login(client)
    body = charity_request(client, h)
    pid = body["product_id"]
    url = f"{API}/admin/products/{pid}"
    # Before any sales, correcting the type is still permitted.
    for kind in ("goods", "charity"):
        assert client.patch(url, headers=ADMIN, json={"kind": kind}).is_success
    order = client.post(API + "/orders", headers=h, json=body).json()
    assert client.patch(url, headers=ADMIN, json={"kind": "goods"}).status_code == 409
    assert client.patch(url, headers=ADMIN, json={"kind": "charity", "subtitle": "更新"}).is_success
    sale = client.post(f"{API}/orders/{order['id']}/after-sale", headers=h, json={"reason": "退款"})
    assert sale.status_code == 400 and "不支持" in sale.json()["detail"]


def test_paid_goods_keep_physical_after_sales(client, db):
    product, h, order = _paid(client, db)
    patch = dict(kind="charity", price=50, cash_price=0, max_deduct_cash=0, storefront=False)
    response = client.patch(f"{API}/admin/products/{product.id}", headers=ADMIN, json=patch)
    assert response.status_code == 409
    assert client.post(f"{API}/orders/{order['id']}/after-sale", headers=h, json={"reason": "退货"}).is_success


def test_case_opened_between_payment_confirmation_and_cancel(client, db, session_factory, monkeypatch):
    _, h, order = _placed(client, db)
    oid = order["id"]
    _pay_row(db, oid).status = "success"  # payment discovered only during cancellation
    db.commit()
    lock = payments.lock_order
    cases = []

    def apply_before_relock(session, order_id):
        if not cases:
            with session_factory() as other:
                buyer = other.get(Order, order_id).user
                cases.append(after_sales.apply(other, buyer, order_id, after_sales.Apply(reason="退货")))
        return lock(session, order_id)

    monkeypatch.setattr(payments, "lock_order", apply_before_relock)
    response = client.post(f"{API}/orders/{oid}/cancel", headers=h)
    assert response.status_code == 400 and "售后" in response.json()["detail"]
    db.expire_all()
    assert db.get(Order, oid).status == "pending_shipment"
    for action in ("accept", "approve"):
        result = client.post(f"{API}/admin/orders/{oid}/after-sale", headers=ADMIN,
                             json=dict(case_id=cases[0]["id"], action=action))
        assert result.is_success, result.text
    assert result.json()["status"] == "refunded"
    db.expire_all()
    assert db.get(Order, oid).status == "refunded" and not after_sales.any_open(db, [oid])


def test_deletion_committed_before_after_sale_user_lock(client, db, session_factory, monkeypatch):
    _, h, order = _paid(client, db)
    oid = order["id"]
    row = db.get(Order, oid)
    row.status = "completed"
    row.shipped_at = row.completed_at = utcnow()
    db.commit()
    lock = after_sales.lock_user

    def delete_before_lock(session, uid):
        with session_factory() as other:
            delete_account(other, uid)
        return lock(session, uid)

    monkeypatch.setattr(after_sales, "lock_user", delete_before_lock)
    response = client.post(f"{API}/orders/{oid}/after-sale", headers=h, json={"reason": "退货"})
    assert response.status_code == 401
    assert not after_sales.any_open(db, [oid])


def test_unpaid_and_closed_exports_exclude_quote(client, db):
    product = cash_product(db)
    product.cost_cents, product.shipping_cost_cents, product.buyer_shipping_cents = 1200, 300, 150
    db.commit()
    h, order = _place(client, product)
    oid = order["id"]
    finance = API + "/admin/opc/finance"
    for state in ("pending_payment", "closed"):
        if state == "closed":
            assert client.post(f"{API}/orders/{oid}/cancel", headers=h).is_success
        data = client.get(f"{finance}/orders/{oid}", headers=ADMIN).json()
        assert data["order_status"] == state
        assert data["quoted_paid"] == order["pay_amount"] and data["quoted_freight"] == 150
        assert data["paid"] == data["receipt"] == data["profit"] == 0
        export = client.post(f"{finance}/export?order_id={oid}", headers=ADMIN)
        with ZipFile(BytesIO(export.content)) as book:
            xml = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
        header, values = [["".join(c.itertext()) for c in r] for r in xml.findall(".//{*}row")]
        cells = dict(zip(header, values))
        assert cells["运费来源"] == "未发货"
        for column in ("用户实付", "用户运费", "商品实收", "供货成本", "运费", "已退款", "净利润", "主理人金额", "渠道金额"):
            assert cells[column] == "0.00", (column, cells)
