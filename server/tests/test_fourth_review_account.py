"""Fourth 12-16 review: account deletion must not reset likes, freezes or
debt; exports and nicknames reject characters XML cannot hold; deletion
waits for an unreported shipment."""
import io
import xml.etree.ElementTree as ET
import zipfile

from sqlalchemy import select

from app.models import FlowerLedger, Like, Order, Submission, User
from app.services.likes import invalidate_likes
from tests.conftest import ADMIN, approve, login, submit
from tests.test_cash_refund import _paid
from tests.test_shipping_report import report  # noqa: F401  (fixture)
from app.wechat import MiniApiError

API = "/api/v1"


def _me(client, h) -> dict:
    return client.get(f"{API}/me", headers=h).json()


def _like(client, h, sid):
    r = client.post(f"{API}/submissions/{sid}/like", json={}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _approved_work(client, openid="author"):
    h = login(client, openid)
    sid = submit(client, h).json()["id"]
    approve(client, sid)
    return sid


# ---------- one like per person, across deleted accounts ----------

def test_relike_after_deletion_is_already_liked(client, db):
    sid = _approved_work(client)
    fan = login(client, "fan")
    assert _like(client, fan, sid)["already_liked"] is False
    for _ in range(3):
        assert client.delete(f"{API}/me", headers=fan).status_code == 200
        fan = login(client, "fan")
        body = _like(client, fan, sid)
        assert body["already_liked"] is True and body["like_count"] == 1
    db.expire_all()
    assert db.get(Submission, sid).like_count == 1
    assert len(db.scalars(select(Like).where(Like.submission_id == sid)).all()) == 1
    rewards = db.scalars(select(FlowerLedger).where(FlowerLedger.reason == "like_received")).all()
    assert sum(e.delta for e in rewards) == 1


def test_relike_blocked_when_prior_like_was_voided(client, db):
    sid = _approved_work(client)
    fan = login(client, "fan")
    _like(client, fan, sid)
    fan_id = _me(client, fan)["id"]
    assert invalidate_likes(db, like_ids=None, user_id=fan_id, since=None, until=None, reason="刷赞") == (1, 1)
    db.commit()
    assert client.delete(f"{API}/me", headers=fan).status_code == 200
    fan = login(client, "fan")
    assert _like(client, fan, sid)["already_liked"] is True
    db.expire_all()
    assert db.get(Submission, sid).like_count == 0


def test_relogin_can_still_like_other_works(client):
    first = _approved_work(client, "a1")
    second = _approved_work(client, "a2")
    fan = login(client, "fan")
    _like(client, fan, first)
    assert client.delete(f"{API}/me", headers=fan).status_code == 200
    fan = login(client, "fan")
    assert _like(client, fan, second)["already_liked"] is False


def test_other_wechat_accounts_unaffected(client):
    sid = _approved_work(client)
    fan = login(client, "fan")
    _like(client, fan, sid)
    assert client.delete(f"{API}/me", headers=fan).status_code == 200
    assert _like(client, login(client, "someone_else"), sid)["already_liked"] is False


# ---------- freeze and debt survive deletion ----------

def test_freeze_and_debt_carry_over(client, db):
    sid = _approved_work(client)
    cheat = login(client, "cheater")
    old_id = _me(client, cheat)["id"]
    u = db.get(User, old_id)
    u.frozen, u.frozen_reason, u.flower_debt = True, "刷赞", 30
    db.commit()
    assert client.delete(f"{API}/me", headers=cheat).status_code == 200
    db.expire_all()
    assert db.get(User, old_id).frozen_reason == "刷赞"  # kept for the next sign-up

    fresh = login(client, "cheater")
    me = _me(client, fresh)
    assert me["id"] != old_id and me["frozen"] is True and me["flower_debt"] == 30
    r = client.post(f"{API}/submissions/{sid}/like", json={}, headers=fresh)
    assert r.status_code == 400
    db.expire_all()
    new = db.get(User, me["id"])
    assert new.frozen_reason == "刷赞"
    assert db.get(User, old_id).flower_debt == 0
    notes = db.scalars(select(FlowerLedger.note).where(FlowerLedger.user_id.in_([old_id, new.id]))).all()
    assert any("30" in (n or "") for n in notes)

    # deleting again does not double the debt, and the freeze still holds
    assert client.delete(f"{API}/me", headers=fresh).status_code == 200
    third = _me(client, login(client, "cheater"))
    assert third["frozen"] is True and third["flower_debt"] == 30


def test_unfrozen_by_operator_stays_unfrozen_after_next_deletion(client, db):
    h = login(client, "redeemed")
    old_id = _me(client, h)["id"]
    u = db.get(User, old_id)
    u.frozen, u.frozen_reason = True, "刷赞"
    db.commit()
    assert client.delete(f"{API}/me", headers=h).status_code == 200
    h = login(client, "redeemed")
    mid = _me(client, h)
    assert mid["frozen"] is True
    r = client.post(f"{API}/admin/users/{mid['id']}/freeze", json={"frozen": False}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert client.delete(f"{API}/me", headers=h).status_code == 200
    assert _me(client, login(client, "redeemed"))["frozen"] is False


def test_plain_deletion_does_not_freeze_next_account(client, db):
    h = login(client, "leaver")
    assert client.delete(f"{API}/me", headers=h).status_code == 200
    me = _me(client, login(client, "leaver"))
    assert me["frozen"] is False and me["flower_debt"] == 0


def test_first_login_unaffected(client, db):
    h = login(client, "newcomer")
    me = _me(client, h)
    assert me["frozen"] is False and me["flower_debt"] == 0
    assert _me(client, login(client, "newcomer"))["id"] == me["id"]
    assert db.scalars(select(FlowerLedger).where(FlowerLedger.user_id == me["id"])).all() == []


# ---------- characters XML 1.0 cannot hold ----------

def test_export_drops_noncharacters(client):
    h = login(client, "nonchar")
    r = submit(client, h, title="作品￿￾")
    assert r.status_code in (200, 201), r.text
    r = client.get(f"{API}/admin/work-desk/export", params={"view": "works"}, headers=ADMIN)
    assert r.status_code == 200
    sheet = zipfile.ZipFile(io.BytesIO(r.content)).read("xl/worksheets/sheet1.xml")
    root = ET.fromstring(sheet)  # well-formed
    texts = [t.text for t in root.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")]
    assert "作品" in texts


def test_nickname_noncharacter_rejected(client):
    h = login(client, "nick")
    for bad in ("阿花￾", "阿花￿", "阿花﷐", "阿花͸"):
        r = client.patch(f"{API}/me", json={"nickname": bad}, headers=h)
        assert r.status_code == 400 and "不支持的字符" in r.json()["detail"], bad


def test_nickname_emoji_still_accepted(client):
    h = login(client, "nick")
    # ZWJ sequences, and an emoji newer than Python's Unicode tables (U+1FAE9)
    for good in ("阿花👩‍🌾", "火❤️‍🔥", "阿花\U0001fae9"):
        r = client.patch(f"{API}/me", json={"nickname": good}, headers=h)
        assert r.status_code == 200, (good, r.text)
    r = client.patch(f"{API}/me", json={"nickname": "阿‍花"}, headers=h)
    assert r.status_code == 400


# ---------- deletion waits for an unreported shipment ----------

def _completed_unreported(client, db, report, openid):
    _, h, o = _paid(client, db, openid=openid)
    order = db.get(Order, o["id"])
    order.transaction_id = "4200000000000000001"
    db.commit()
    report.error = MiniApiError("system error", -1)
    r = client.post(f"{API}/admin/orders/{o['id']}/ship", headers=ADMIN,
                    json={"logistics_type": 1, "express_company": "SF", "tracking_no": "SF123"})
    assert r.status_code == 200 and r.json()["shipping_reported"] is False
    assert client.post(f"{API}/orders/{o['id']}/confirm", headers=h).status_code == 200
    return h, o["id"]


def test_deletion_waits_for_shipping_report(client, db, report):
    h, oid = _completed_unreported(client, db, report, "leaver_paid")
    r = client.delete(f"{API}/me", headers=h)
    assert r.status_code == 400 and r.json()["detail"] == "有订单的发货信息还在同步中，请稍后再注销"
    report.error = None
    assert client.post(f"{API}/admin/orders/{oid}/report-shipping", headers=ADMIN).status_code == 200
    assert report.calls[-1]["payer"]["openid"] == "leaver_paid"
    assert client.delete(f"{API}/me", headers=h).status_code == 200


def test_deletion_not_blocked_without_reporting(client, db):
    # mock pay: nothing is ever reported, so nothing to wait for
    _, h, o = _paid(client, db, openid="mock_buyer")
    assert client.post(f"{API}/admin/orders/{o['id']}/ship", headers=ADMIN,
                       json={"logistics_type": 4}).status_code == 200
    assert client.post(f"{API}/orders/{o['id']}/confirm", headers=h).status_code == 200
    assert client.delete(f"{API}/me", headers=h).status_code == 200
