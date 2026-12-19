"""Regression cases for changes of session, promoter and statement recipient."""
from datetime import timedelta
from io import BytesIO
from zipfile import ZipFile

import pytest

from app.models import CommissionBill, Invitation, Order, Promoter, PromotionSource
from tests.conftest import ADMIN, cash_quote
from tests.test_dual_chain_review import API, PROMOTERS, ADDRESS, scan, cash_product, _promoter
from tests.test_order_finance import DAY, ROOT, example, run


def change_owner(client, pid, uid):
    response = client.patch(f"{PROMOTERS}/{pid}", headers=ADMIN, json={"user_id": uid})
    assert response.is_success, response.text


def sale(client, db, pid):
    product = cash_product(db, cash_price=200, max_deduct_cash=0)
    _, h = scan(client, "secondBuyer", invite_code=db.get(Promoter, pid).invite_code)
    quote = cash_quote(client, h, product.id)
    body = dict(product_id=product.id, expected_quote=quote, address=ADDRESS)
    oid = client.post(API + "/orders", headers=h, json=body).json()["id"]
    assert client.post(f"{API}/pay/mock/{oid}/succeed", headers=h).is_success
    order = db.get(Order, oid)
    order.status, order.completed_at = "completed", DAY.replace(month=3) - timedelta(days=10)
    db.commit()
    return oid


def action(client, bill, kind, uid):
    return client.post(f"{ROOT}/bills/{bill.id}", headers=ADMIN, json=dict(
        action=kind, expected_due=int(bill.amount + bill.carry),
        expected_owner_user_id=uid, reference=f"sim-{bill.id}"))


def test_inviter_survives_earlier_scan_and_inactive_source_is_skipped(client, db):
    a = _promoter(client, type="OPC_MANAGER", name="A")
    b = _promoter(client, type="OPC_MANAGER", name="B")
    sender, _ = scan(client, "sender", source=b["promotion_source"])
    entries = [dict(source=a["promotion_source"]), dict(source=sender["share_source"])]
    member, _ = scan(client, "new", entries=entries)
    assert db.get(Invitation, member["id"]).inviter_id == sender["id"]
    assert db.get(PromotionSource, member["id"]).promoter_id == a["id"]
    assert client.patch(f"{PROMOTERS}/{a['id']}", headers=ADMIN, json=dict(status="INACTIVE")).is_success
    for i, data in enumerate([dict(entries=entries), dict(source=a["promotion_source"], invite_code=b["invite_code"])]):
        member, _ = scan(client, f"guest{i}", **data)
        assert db.get(PromotionSource, member["id"]).promoter_id == b["id"]
    member, h = scan(client, "signedIn")
    assert client.post(API + "/opc/bind", headers=h, json=dict(entries=entries)).is_success
    assert db.get(PromotionSource, member["id"]).promoter_id == b["id"]


def test_buyer_change_invalidates_quote(client, db):
    _, first = scan(client, "a")
    _, second = scan(client, "b")
    p = cash_product(db)
    quote = cash_quote(client, first, p.id)
    body = dict(product_id=p.id, expected_quote=quote, address=ADDRESS)
    for key in ("buyer_id", None):
        assert client.post(API + "/orders", headers=second, json=body).status_code == 409
        if key:
            quote.pop(key)
    db.refresh(p)
    assert p.stock == 10 and not db.query(Order).count()


@pytest.mark.parametrize("when", ["before_refund", "after_refund", "same_period"])
def test_refund_and_debt_stay_with_original_payee(client, db, when):
    oid, old, pid, _ = example(client, db)
    assert run(db) == 1
    first = db.query(CommissionBill).filter_by(promoter_id=pid).one()
    original = first.owner_user_id
    assert action(client, first, "approve", original).is_success
    assert action(client, first, "paid", original).is_success
    member, new = scan(client, "new")
    if when != "after_refund":
        change_owner(client, pid, member["id"])
    assert client.post(f"{ROOT}/orders/{oid}", headers=ADMIN, json=dict(
        kind="partial", amount=100, reference="test1", note="模拟")).is_success
    if when != "same_period":
        assert run(db, DAY.replace(month=2)) == 1
    if when == "after_refund":
        change_owner(client, pid, member["id"])
    other = sale(client, db, pid)
    assert run(db, DAY.replace(month=3)) == (2 if when == "same_period" else 1)
    assert run(db, DAY.replace(month=3)) == 0
    rows = db.query(CommissionBill).filter(CommissionBill.promoter_id == pid,
                                         CommissionBill.id != first.id).all()
    assert len(rows) == 2
    assert {r.owner_user_id: (r.amount, r.carry) for r in rows} == {original: (-35, 0), member["id"]: (70, 0)}
    for row in rows:
        owner, stranger, expected = (old, new, oid) if row.owner_user_id == original else (new, old, other)
        url = f"{API}/me/opc/bills/{row.id}"
        assert client.get(url, headers=stranger).status_code == 404
        items = client.get(url, headers=owner).json()["items"]
        assert [(i["order"], i["amount"]) for i in items] == [(expected, row.amount)]
    assert client.get(f"{ROOT}/bills/{first.id}", headers=ADMIN).json()["bill"]["state"] == "paid"


def test_payee_required_and_dashboard_follows_first_close(client, db):
    oid, _, pid, cid = example(client, db)
    member, h = scan(client, "next")
    uid = member["id"]
    change_owner(client, pid, uid)
    assert run(db) == 1
    dashboard = client.get(API + "/me/opc", headers=h).json()
    assert dashboard["manager"]["settled_commission"] == "0.70"
    assert dashboard["ledgers"][0]["order_id"] == oid
    b = db.query(CommissionBill).filter_by(promoter_id=pid).one()
    unassigned = db.query(CommissionBill).filter_by(promoter_id=cid).one()
    assert action(client, unassigned, "approve", uid).status_code == 400
    assert action(client, b, "approve", uid).is_success
    third, _ = scan(client, "third")
    change_owner(client, pid, third["id"])
    details = client.get(f"{ROOT}/bills/{b.id}", headers=ADMIN).json()["bill"]
    assert details["owner_user_id"] == uid and details["current_user_id"] == third["id"]
    assert action(client, b, "paid", third["id"]).status_code == 409
    assert action(client, b, "paid", uid).status_code == 409  # stale view before reassignment
    assert client.post(f"{ROOT}/bills/{b.id}", headers=ADMIN, json=dict(
        action="paid", expected_due=70, expected_owner_user_id=uid,
        expected_current_user_id=third["id"], reference="sim-confirmed")).is_success
    exported = client.post(f"{ROOT}/export?bid={b.id}", headers=ADMIN)
    assert "原收款会员ID" in ZipFile(BytesIO(exported.content)).read("xl/worksheets/sheet1.xml").decode()


def test_frozen_channel_and_manager_cannot_pay_same_person(client, db):
    manager, _ = scan(client, "manager")
    former, _ = scan(client, "former")
    channel = _promoter(client, type="CHANNEL_CENTER", name="C1", user_id=former["id"])
    other = _promoter(client, type="CHANNEL_CENTER", name="C2")
    m = _promoter(client, type="OPC_MANAGER", name="M", user_id=manager["id"], channel_center_id=channel["id"])
    oid = sale(client, db, m["id"])
    assert client.patch(f"{PROMOTERS}/{m['id']}", headers=ADMIN, json=dict(channel_center_id=other["id"])).is_success
    change_owner(client, channel["id"], manager["id"])
    assert client.get(f"{ROOT}/orders/{oid}", headers=ADMIN).json()["status"] == "pending_hold"
    assert run(db, DAY.replace(month=3)) == 0
    assert db.query(CommissionBill).count() == 0
    change_owner(client, channel["id"], former["id"])
    assert run(db, DAY.replace(month=4)) == 1
    assert {b.owner_user_id for b in db.query(CommissionBill)} == {manager["id"], former["id"]}
