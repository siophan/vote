"""Exceptional receipts and invitations arriving during the registration request."""
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.config import get_settings
from app.models import CommissionLedger, FinanceChange, Invitation, OrderFinance, Payment, PromotionSource, User
from app.pay import TradeState
from app.services.payments import on_refund_result
from tests.conftest import ADMIN, submit
from tests.test_cash_close import _mismatched
from tests.test_dual_chain_review import API, scan, _promoter
from tests.test_order_finance import ROOT


@pytest.mark.parametrize("amount,offline", [(1, False), (1, True), (2590, False)])
def test_actual_receipt_and_refund_agree(client, db, monkeypatch, amount, offline):
    _, h, order, no, fake = _mismatched(client, db, monkeypatch, refund_error=offline)
    oid = order["id"]
    fake.states[no] = TradeState("SUCCESS", "4200TXN", amount)
    path = f"{API}/admin/orders/{oid}/refund"
    response = client.post(path, headers=ADMIN)
    assert response.is_success
    if offline:
        pending = response.json()
        assert pending["actual_paid_cents"] == amount and pending["refund_cents"] == 0
        assert pending["payments"][-1]["amount"] == amount
        response = client.post(path + "/mark-offline", headers=ADMIN, json={"note": "已核实"})
    result = response.json()
    assert result["pay_amount"] == 2490 and result["status"] == "refunded"
    assert result["refund_cents"] == result["actual_paid_cents"] == amount
    assert client.get(API + "/me/orders", headers=h).json()[0]["refund_cents"] == amount
    db.expire_all()
    refund = db.query(Payment).filter_by(order_id=oid, kind="refund").one()
    assert refund.amount == amount
    if not offline:
        on_refund_result(db, refund.out_no, "SUCCESS", None, None)
    db.expire_all()
    assert db.get(OrderFinance, oid).refunded == amount
    assert db.query(FinanceChange).filter_by(order_id=oid, kind="refund").one().amount == amount
    assert not db.query(CommissionLedger).filter_by(order_id=oid).count()
    details = client.get(f"{ROOT}/orders/{oid}", headers=ADMIN).json()
    assert details["paid"] == details["refunded"] == details["changes"][0]["amount"] == amount
    assert details["profit"] == details["manager_amt"] == details["channel_amt"] == 0


def signup(client, name, **args):
    r = client.post(API + "/auth/login", json=dict(code="x", dev_openid=name, **args)).json()
    return r["user"]["id"], {"Authorization": "Bearer " + r["token"]}, r.get("signup_ticket")


@pytest.mark.parametrize("entry", ["personal", "poster", "signed"])
def test_late_invite_preserves_commercial_source(client, db, entry):
    first = _promoter(client, type="OPC_MANAGER", name="A")
    second = _promoter(client, type="OPC_MANAGER", name="B")
    friend, _ = scan(client, "friend", source=second["promotion_source"])
    other, _ = scan(client, "other")
    uid, h, ticket = signup(client, "new", source=first["promotion_source"])
    assert ticket
    payload = {"personal": dict(personal_from=friend["id"]),
               "poster": dict(invite_code=db.get(User, friend["id"]).invite_code),
               "signed": dict(entries=[dict(source=friend["share_source"])])}[entry]
    for data in (payload, payload, dict(personal_from=other["id"])):
        response = client.post(API + "/opc/bind", headers=h, json=dict(data, signup_ticket=ticket))
        assert response.status_code == (409 if "entries" in data else 200)
    assert db.get(Invitation, uid).inviter_id == friend["id"]
    assert db.get(PromotionSource, uid).promoter_id == first["id"]
    assert signup(client, "new")[2] is None


def test_no_invitation_after_submission_or_for_another_account(client, db):
    friend, _ = scan(client, "friend")
    uid, h, ticket = signup(client, "new")
    uid2, h2, _ = signup(client, "other")
    late = dict(signup_ticket=ticket, personal_from=friend["id"])
    client.post(API + "/opc/bind", headers=h2, json=late)
    assert db.get(Invitation, uid2) is None
    expired = jwt.encode(dict(typ="signup-invite", sub=str(uid), exp=datetime.now(UTC)-timedelta(minutes=1)),
                         get_settings().JWT_SECRET, algorithm="HS256")
    client.post(API + "/opc/bind", headers=h, json=dict(late, signup_ticket=expired))
    assert db.get(Invitation, uid) is None
    assert submit(client, h).is_success
    client.post(API + "/opc/bind", headers=h, json=late)
    assert db.get(Invitation, uid) is None
