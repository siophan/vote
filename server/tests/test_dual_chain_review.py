"""Regression tests for the two attribution and accounting reviews."""
from decimal import Decimal

import pytest

from app.models import (CommissionBill, Invitation, Order, PromotionSource,
                        User, utcnow)
from app.services import opc
from tests.conftest import ADMIN, cash_quote, login
from tests.test_cash_shop import cash_product
from tests.test_opc_third_review import _promoter
from tests.test_order_finance import ROOT, example, run
from tests.test_promotion_v2 import scan
from tests.test_shop import ADDRESS

API = "/api/v1"
PROMOTERS = API + "/admin/opc/promoters"


def test_personal_invitation_and_direct_source_coexist(client, db):
    actor = _promoter(client, name="M", type="OPC_MANAGER")
    inviter, _ = scan(client, "friend")
    uid = inviter["id"]
    for i, context in enumerate([dict(invite_code=db.get(User, uid).invite_code), dict(personal_from=uid)]):
        buyer, _ = scan(client, f"guest{i}", source=actor["promotion_source"], **context)
        assert db.get(Invitation, buyer["id"]).inviter_id == uid
        assert db.get(PromotionSource, buyer["id"]).promoter_id == actor["id"]
    guest, _ = scan(client, "direct", source=actor["promotion_source"])
    assert db.get(Invitation, guest["id"]) is None


def test_manual_manager_and_channel_must_be_distinct(client, db):
    owner, _ = scan(client, "owner")
    other, _ = scan(client, "other")
    channel = _promoter(client, name="C", type="CHANNEL_CENTER", user_id=owner["id"])
    args = dict(name="M", type="OPC_MANAGER", user_id=owner["id"])
    link = dict(channel_center_id=channel["id"])
    assert client.post(PROMOTERS, headers=ADMIN, json=args | link).status_code == 400
    manager = _promoter(client, **args)
    path = PROMOTERS + "/" + str(manager["id"])
    assert client.patch(path, headers=ADMIN, json=link).status_code == 400
    assert client.patch(path, headers=ADMIN, json=link | dict(user_id=other["id"])).status_code == 200
    ch = PROMOTERS + "/" + str(channel["id"])
    assert client.patch(ch, headers=ADMIN, json=dict(user_id=other["id"])).status_code == 400
    assert client.patch(path, headers=ADMIN, json=dict(user_id=owner["id"])).status_code == 400
    assert client.patch(ch, headers=ADMIN, json=dict(status="INACTIVE")).status_code == 200
    assert client.post(PROMOTERS, headers=ADMIN, json=link | dict(name="X", type="OPC_MANAGER")).status_code == 400


@pytest.mark.parametrize("change", ["replace", "remove", "add"])
def test_source_confirmation_before_stock_and_deduction(client, db, change):
    a = _promoter(client, name="A", type="OPC_MANAGER")
    b = _promoter(client, name="B", type="OPC_MANAGER")
    user, h = scan(client, "buyer", **({} if change == "add" else dict(source=a["promotion_source"])))
    p = cash_product(db)
    old = cash_quote(client, h, p.id)
    if change != "add":
        assert client.patch(f"{PROMOTERS}/{a['id']}", headers=ADMIN, json=dict(status="INACTIVE")).is_success
    if change != "remove":
        assert client.post(API+"/opc/bind", headers=h, json=dict(source=b["promotion_source"])).is_success
    body = dict(product_id=p.id, address=ADDRESS, expected_quote=old)
    response = client.post(API+"/orders", headers=h, json=body)
    assert response.status_code == 409 and "来源" in response.json()["detail"]
    db.refresh(p)
    assert p.stock == 10 and db.query(Order).count() == 0
    body["expected_quote"] = cash_quote(client, h, p.id)
    new = client.post(API+"/orders", headers=h, json=body)
    assert new.is_success
    assert db.get(Order, new.json()["id"]).source_promoter_id == (None if change == "remove" else b["id"])


def test_statement_owner_survives_reassignment(client, db):
    oid, old, pid, _ = example(client, db)
    assert run(db) == 1
    b = db.query(CommissionBill).filter_by(promoter_id=pid).one()
    member, new = scan(client, "next")
    assert client.patch(f"{PROMOTERS}/{pid}", headers=ADMIN, json=dict(user_id=member["id"])).is_success
    url = API + "/me/opc/bills"
    assert client.get(f"{url}/{b.id}", headers=new).status_code == 404
    assert client.get(f"{url}/{b.id}", headers=old).json()["items"][0]["order"] == oid
    assert not client.get(url, params={"pid": pid}, headers=new).json()["items"]
    assert len(client.get(url, params={"pid": pid}, headers=old).json()["items"]) == 1
    assert client.get(API + "/me/opc", headers=old).json()["statement_roles"] == ["OPC_MANAGER"]
    for headers, expected in [(old, 1), (new, 0)]:
        rows = client.get(url, params={"role": "OPC_MANAGER"}, headers=headers).json()["items"]
        assert len(rows) == expected
        assert not client.get(url, params={"role": "CHANNEL_CENTER"}, headers=headers).json()["items"]
    dash = client.get(API + "/me/opc", headers=new).json()
    assert not dash["ledgers"] and Decimal(dash["manager"]["settled_commission"]) == 0


def test_refund_never_offsets_other_orders_gmv(client, db):
    oid, _, pid, _ = example(client, db)
    month = opc.month_str(utcnow())
    assert opc.promoter_month_gmv(db, pid, month) == 8
    for i, (amount, remaining) in enumerate([(799, Decimal("0.01")), (1, 0), (100, 0)]):
        r = client.post(f"{ROOT}/orders/{oid}", headers=ADMIN,
                        json=dict(kind="partial", amount=amount, reference=f"r{i}", note="核实"))
        assert r.is_success and opc.promoter_month_gmv(db, pid, month) == remaining
    assert r.json()["profit"] == -700
    assert client.post(f"{API}/admin/orders/{oid}/refund", headers=ADMIN).is_success
    assert opc.promoter_month_gmv(db, pid, month) == 0
