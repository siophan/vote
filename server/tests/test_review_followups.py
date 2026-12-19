"""Regressions for the 235f63e review: legacy checkout, disputed refunds, finance
listing filters, dropped sources and invitations skipped for a frozen inviter."""
import json

from sqlalchemy import select

from app import pay
from app.models import FinanceChange, Invitation, Order, OrderFinance, Product, User
from app.services import settlements as svc
from tests.conftest import ADMIN, approve, login, submit
from tests.test_cash_refund import _cancel, _paid, _rows
from tests.test_invitations import _login_from, _uid
from tests.test_order_finance import ROOT, example
from tests.test_opc_third_review import _promoter
from tests.test_shop import ADDRESS
from tests.test_wechat_pay_client import _client, _response

API = "/api/v1"


def _role(client, role):
    data = dict(username="followup-" + role, password="test-password-123")
    assert client.post(API + "/admin/accounts", headers=ADMIN, json=data | {"role": role}).is_success
    token = client.post(API + "/admin/auth/login", json=data).json()["token"]
    return {"Authorization": "Bearer " + token}


def test_legacy_checkout_without_quote_keeps_source(client, db):
    manager = _promoter(client, type="OPC_MANAGER", name="主理人乙")
    product = Product(name="旧版", price=0, kind="goods", cash_price=1000, max_deduct_cash=0,
                      storefront=True, stock=5)
    db.add(product)
    db.commit()
    buyer = login(client, "legacy-buyer")
    assert client.post(API + "/opc/bind", headers=buyer,
                       json=dict(source=manager["promotion_source"])).status_code == 200
    r = client.post(API + "/orders", headers=buyer,
                    json=dict(product_id=product.id, quantity=1, address=ADDRESS))
    assert r.status_code == 200, r.text
    assert db.get(Order, r.json()["id"]).source_promoter_id == manager["id"]


def _mismatched(client, db, monkeypatch):
    _, h, order = _paid(client, db)

    def reply(request):
        data = json.loads(request.content)
        data["amount"]["refund"] = 100
        return _response(200, dict(data, status="SUCCESS"))

    monkeypatch.setattr(pay, "pay_client_for", lambda db: _client(reply))
    assert _cancel(client, h, order["id"]).json()["status"] == "refunding"
    return order


def test_disputed_refund_can_be_verified_once(client, db, monkeypatch):
    order = _mismatched(client, db, monkeypatch)
    oid, path = order["id"], f"{API}/admin/orders/{order['id']}"
    listed = client.get(API + "/admin/orders", headers=ADMIN, params=dict(status="refunding")).json()["items"]
    shown, = [o for o in listed if o["id"] == oid]
    assert shown["refund_mismatch"] and not shown["refund_retryable"] and not shown["refund_offline_allowed"]
    resolve = path + "/refund/resolve-mismatch"
    body = dict(amount=100, note="商户平台查询实退 1.00 元")
    assert client.post(resolve, headers=_role(client, "commerce"), json=body).status_code == 403
    assert client.post(resolve, headers=ADMIN, json=dict(body, amount=order["pay_amount"] + 1)).status_code == 400
    r = client.post(resolve, headers=ADMIN, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "refunded"
    db.expire_all()
    row, = _rows(db, oid, "refund")
    assert row.status == "success" and row.notify_raw["resolved"]["amount"] == 100
    assert "amount" in row.notify_raw  # the disputed receipt stays as evidence
    assert db.get(OrderFinance, oid).refunded == 100
    assert client.post(resolve, headers=ADMIN, json=body).status_code == 400
    assert db.scalar(select(FinanceChange.amount).where(FinanceChange.order_id == oid)) == 100


def test_finance_status_filter_matches_state(client, db):
    oid, _, _, _ = example(client, db)
    for status in ("ready", "waiting", "unpaid", "settled", "excluded", "pending_hold", "adjusting", "reversed"):
        listed = [i["id"] for i in client.get(ROOT + "/orders", headers=ADMIN, params=dict(status=status)).json()["items"]]
        order, f = db.get(Order, oid), db.get(OrderFinance, oid)
        expected = svc.state(db, order, f, svc.utcnow()) == status
        assert (oid in listed) == expected, status
    assert client.get(ROOT + "/orders", headers=ADMIN, params=dict(status="bogus")).json()["items"] == []


def test_dropped_source_is_not_listed_under_the_promoter(client, db):
    oid, _, pid, _ = example(client, db)
    db.get(Order, oid).source_promoter_id = None
    db.commit()
    assert client.get(ROOT + "/orders", headers=ADMIN, params=dict(pid=pid)).json()["items"] == []
    detail = client.get(f"{ROOT}/orders/{oid}", headers=ADMIN).json()
    assert detail["manager"] is None and detail["manager_name"] == "" and detail["tier"] is None
    assert detail["candidate_manager"] == pid and detail["status"] == "excluded"


def test_frozen_inviter_is_skipped_not_invalidated(client, db):
    inviter = login(client, "frozen-inviter")
    h, new_id = _login_from(client, "frozen-invitee", _uid(client, inviter))
    sid = submit(client, h).json()["id"]
    db.get(User, _uid(client, inviter)).frozen = True
    db.commit()
    approve(client, sid)
    db.expire_all()
    inv = db.get(Invitation, new_id)
    assert inv.status == "skipped" and inv.rewarded_at is None and inv.first_submission_id == sid
    summary = client.get(API + "/me/flowers/summary", headers=inviter).json()
    assert summary["invites"]["skipped"] == 1
