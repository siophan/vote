"""Regression coverage for payment reconciliation, account races and work review."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event as Signal

import httpx
import pytest

from app import pay
from app.models import Enrollment, Event, Like, OrderFinance, Submission, User, UserAttribution
from app.pay import TradeState
from app.rules import china_day
from app.services import events, likes, opc, payments, users
from app.services.orders import lock_order
from tests.conftest import ADMIN, TEST_DATABASE_URL, approve, balance, login, submit
from tests.test_cash_close import FakePay, _use
from tests.test_cash_refund import (
    _admin, _admin_row, _cancel, _order, _paid, _place, _post_refund_notify, _refund_resource,
    _rows, _stats, _stock, cash_product, wx_refund,
)
from tests.test_service_bookings_rules import _attributed
from tests.test_wechat_pay_client import _client, _response

API = "/api/v1"


@pytest.mark.parametrize("field", ["refund", "total", "missing", "trade", "transaction"])
def test_refund_notify_mismatch_holds_for_matching_confirmation(client, db, wx_refund, field):
    _, h, order = _paid(client, db)
    oid = order["id"]
    _cancel(client, h, oid)
    receipt = _refund_resource(db, oid)
    if field == "missing":
        receipt.pop("amount")
    elif field == "trade":
        receipt["out_trade_no"] = "another-order"
    elif field == "transaction":
        receipt["transaction_id"] = "another-payment"
    else:
        receipt["amount"][field] = 100
    for _ in range(2):
        assert _post_refund_notify(client, receipt).status_code == 204
    assert _order(db, oid).status == "refunding"
    assert db.get(OrderFinance, oid).refunded == 0
    refund = _rows(db, oid, "refund")[0]
    assert refund.status == "mismatch" and refund.notify_raw == receipt
    assert _stats(client)["refund_abnormal"] == 1
    assert _admin(client, oid, "refund/retry").status_code == 400
    assert _admin(client, oid, "refund/mark-offline", note="manual").status_code == 400
    assert _post_refund_notify(client, _refund_resource(db, oid)).status_code == 204
    assert _order(db, oid).status == "refunded"
    assert db.get(OrderFinance, oid).refunded == order["pay_amount"]


def test_refund_after_partial_checks_remaining_and_original_total(client, db, wx_refund):
    _, h, order = _paid(client, db)
    oid = order["id"]
    assert client.post(f"{API}/admin/opc/finance/orders/{oid}", headers=ADMIN,
                       json=dict(kind="partial", reference="partial1", amount=100, note="verified")).is_success
    assert _cancel(client, h, oid).is_success
    receipt = _refund_resource(db, oid)
    receipt["amount"]["refund"] -= 100
    receipt["amount"]["payer_refund"] -= 100
    assert _post_refund_notify(client, receipt).status_code == 204
    assert _order(db, oid).status == "refunded"
    assert db.get(OrderFinance, oid).refunded == order["pay_amount"]


def test_sync_refund_mismatch_is_not_booked(client, db, monkeypatch):
    import json
    _, h, order = _paid(client, db)
    oid = order["id"]

    def reply(request):
        data = json.loads(request.content)
        data["amount"]["refund"] = 100
        return _response(200, dict(data, status="SUCCESS"))

    monkeypatch.setattr(pay, "pay_client_for", lambda db: _client(reply))
    assert _cancel(client, h, oid).json()["status"] == "refunding"
    assert _rows(db, oid, "refund")[0].status == "mismatch"
    assert db.get(OrderFinance, oid).refunded == 0


def test_refund_timeout_never_authorizes_offline(client, db, wx_refund, monkeypatch):
    _, h, order = _paid(client, db)
    oid = order["id"]

    def timeout(request):
        raise httpx.ReadTimeout("response lost", request=request)

    with monkeypatch.context() as patch:
        patch.setattr(pay, "pay_client_for", lambda db: _client(timeout))
        assert _cancel(client, h, oid).json()["status"] == "refunding"
    refund = _rows(db, oid, "refund")[0]
    assert refund.status == "pending"
    assert not _admin_row(client, oid)["refund_offline_allowed"]
    assert _admin(client, oid, "refund/mark-offline", note="manual").status_code == 400
    assert _post_refund_notify(client, _refund_resource(db, oid)).status_code == 204
    assert _order(db, oid).status == "refunded"
    assert len(_rows(db, oid, "refund")) == 1


def test_unknown_legacy_failure_cannot_be_marked_offline(client, db, wx_refund):
    _, h, order = _paid(client, db)
    oid = order["id"]
    _cancel(client, h, oid)
    refund = _rows(db, oid, "refund")[0]
    refund.status, refund.notify_raw = "failed", None
    db.commit()
    flags = _admin_row(client, oid)
    assert flags["refund_retryable"] and not flags["refund_offline_allowed"]
    assert _admin(client, oid, "refund/mark-offline", note="manual").status_code == 400


def test_late_mismatched_payment_after_close_only_returns_cash(client, db, monkeypatch):
    p = cash_product(db)
    h, order = _place(client, p)
    oid = order["id"]
    assert _cancel(client, h, oid).json()["status"] == "closed"
    original_stock, original_balance = _stock(db, p.id), balance(client, h)
    no = _order(db, oid).out_trade_no
    actual = order["pay_amount"] - 1
    with pytest.raises(payments.PayAmountMismatch):
        payments.mark_paid(db, lock_order(db, oid), "late", actual, None)
    fake = _use(monkeypatch, FakePay({no: TradeState("SUCCESS", "late", actual)}))
    result = _admin(client, oid)
    assert result.json()["status"] == "refunded"
    assert result.json()["actual_paid_cents"] == actual
    assert _admin(client, oid).status_code == 400
    assert fake.calls == [("query", no), ("refund", no, actual)]
    assert _stock(db, p.id) == original_stock and balance(client, h) == original_balance
    assert db.get(OrderFinance, oid).refunded == actual


@pytest.mark.skipif(TEST_DATABASE_URL.startswith("sqlite"), reason="requires PostgreSQL FK locks")
@pytest.mark.parametrize("action", ["submission", "like"])
def test_delete_locks_account_while_writer_waits(client, db, monkeypatch, action):
    h = login(client, "fan")
    uid = client.get(API + "/me", headers=h).json()["id"]
    if action == "like":
        wid = submit(client, login(client, "author")).json()["id"]
        approve(client, wid)
    writer_ready, deleting = Signal(), Signal()
    owner_lock = users.lock_user
    service, name = (events, "lock_user") if action == "submission" else (likes, "lock_users")
    lock = getattr(service, name)

    def delete_lock(*args):
        user = owner_lock(*args)
        deleting.set()
        return user

    def writer_lock(*args):
        writer_ready.set()
        assert deleting.wait(10)
        return lock(*args)

    monkeypatch.setattr(users, "lock_user", delete_lock)
    monkeypatch.setattr(service, name, writer_lock)
    with ThreadPoolExecutor(max_workers=2) as pool:
        if action == "like":
            writer = pool.submit(client.post, f"{API}/submissions/{wid}/like", headers=h)
        else:
            writer = pool.submit(submit, client, h)
        assert writer_ready.wait(10)
        deletion = pool.submit(client.delete, API + "/me", headers=h)
        assert deletion.result(timeout=15).is_success
        assert writer.result(timeout=15).status_code == 400
    assert db.get(User, uid).deleted_at
    for model in (Enrollment, Submission, Like):
        assert not db.query(model).filter_by(user_id=uid).count()


def test_deleted_author_cannot_be_edited_or_approved(client, db):
    h = login(client)
    wid = submit(client, h).json()["id"]
    assert client.delete(API + "/me", headers=h).is_success
    path = f"{API}/admin/submissions/{wid}"
    body = dict(feed_token="new", finder_user_name="test", revision=0)
    assert client.post(path + "/review", headers=ADMIN, json=dict(body, action="approve")).status_code == 400
    for url in (path, f"{API}/admin/works/{wid}"):
        assert client.patch(url, headers=ADMIN, json=body).status_code == 400
    sub = db.get(Submission, wid)
    assert sub.status == "pending" and not sub.feed_token and not sub.finder_user_name


def test_repeat_approval_does_not_extend_attribution(client, db, monkeypatch):
    h, uid = _attributed(client, db, "repeat")
    wid = submit(client, h).json()["id"]
    approve(client, wid)
    db.expire_all()
    old = db.get(UserAttribution, uid)
    before = (old.valid_until, old.last_activity_at)
    monkeypatch.setattr(opc, "utcnow", lambda: datetime.now(UTC) + timedelta(days=300))
    approve(client, wid, feed_token="replacement")
    db.expire_all()
    assert (old.valid_until, old.last_activity_at) == before
    assert db.get(Submission, wid).feed_token == "token/replacement"
    assert client.post(f"{API}/admin/submissions/{wid}/review", headers=ADMIN,
                       json={"action": "reject", "reason": "correction"}).is_success
    approve(client, wid)
    db.expire_all()
    assert (old.valid_until, old.last_activity_at) == before


def test_empty_playback_credential_never_earns_rewards(client, db):
    h = login(client)
    wid = submit(client, h).json()["id"]
    before = balance(client, h)
    path = f"{API}/admin/submissions/{wid}"
    for token in ("token/", " token/  ", "token/token/", "x" * 1000):
        r = client.post(path + "/review", headers=ADMIN, json=dict(action="approve", feed_token=token))
        assert r.status_code == 400
    assert balance(client, h) == before
    assert db.get(Submission, wid).status == "pending"
    approve(client, wid)
    assert client.patch(path, headers=ADMIN, json=dict(feed_token="token/")).status_code == 400


def test_deadlines_must_be_after_season_start(client, db):
    root = API + "/admin/programme"
    e = db.get(Event, 1)
    period = next(x for x in client.get(root, headers=ADMIN).json()["seasons"] if x["id"] == e.season_id)
    day = china_day() + timedelta(days=1)
    end = day.isoformat() + "T00:00:00+08:00"
    config = dict(title=e.title, registration_ends_at=end, voting_ends_at=end)
    assert client.put(root + "/events/1", headers=ADMIN, json=config).is_success
    path = root + "/seasons/" + str(period["id"])
    for start in (day, day + timedelta(days=1)):
        assert client.put(path, headers=ADMIN, json={**period, "starts_on": start.isoformat()}).status_code == 400
    early = period["starts_on"] + "T00:00:00+08:00"
    config.update(registration_ends_at=early, voting_ends_at=early)
    assert client.put(root + "/events/1", headers=ADMIN, json=config).status_code == 400
    assert client.patch(API + "/admin/events/1", headers=ADMIN, json={"voting_ends_at": early}).status_code == 400
