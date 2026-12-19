"""Fourth review (12-16): admin flower adjustments, share counts, video links
and frozen check-ins."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from app.models import AdminAudit, FlowerLedger, User, WorkReferral
from app.rules import normalize_video_url
from tests.conftest import ADMIN, ADMIN_USERNAME, TEST_DATABASE_URL, approve, login, submit

API = "/api/v1"


def _uid(client, h):
    return client.get(API + "/me", headers=h).json()["id"]


def _adjust(client, uid, **body):
    body.setdefault("note", "线下活动补发")
    return client.post(f"{API}/admin/users/{uid}/flowers", json=body, headers=ADMIN)


def _adjust_rows(db, uid):
    db.expire_all()
    return db.scalars(select(FlowerLedger).where(FlowerLedger.user_id == uid,
                                                 FlowerLedger.reason == "admin_adjust")).all()


# ---------- 1. deleted accounts take no manual changes ----------


def test_deleted_account_refuses_grant_and_waiver_but_ledger_stays_readable(client, db):
    h = login(client, "gone")
    uid = _uid(client, h)
    db.get(User, uid).flower_debt = 30
    db.commit()
    assert client.delete(API + "/me", headers=h).status_code == 200

    r = _adjust(client, uid, delta=500)
    assert r.status_code == 400 and r.json()["detail"] == "该用户已注销"
    r = client.post(f"{API}/admin/users/{uid}/debt/waive", json={"note": "申诉通过"}, headers=ADMIN)
    assert r.status_code == 400 and r.json()["detail"] == "该用户已注销"
    r = client.post(f"{API}/admin/users/{uid}/freeze", json={"frozen": False}, headers=ADMIN)
    assert r.status_code == 400 and r.json()["detail"] == "该用户已注销"

    db.expire_all()
    u = db.get(User, uid)
    assert u.flower_balance == 0 and u.flower_debt == 30
    assert client.get(f"{API}/admin/users/{uid}/ledger", headers=ADMIN).status_code == 200
    assert _adjust(client, 999999, delta=5).status_code == 404


# ---------- 2. traceable, idempotent manual adjustments ----------


def test_adjust_records_operator_and_amount(client, db):
    h = login(client, "audit")
    uid = _uid(client, h)
    r = _adjust(client, uid, delta=99999, note="x")
    assert r.status_code == 200 and r.json()["flower_balance"] == 99999

    [entry] = _adjust_rows(db, uid)
    assert (entry.ref_type, entry.ref_id, entry.note) == ("admin", 1, "x")  # the note the member sees stays as typed
    audit = db.scalars(select(AdminAudit).where(AdminAudit.resource.startswith(f"users/{uid}/flowers"))).one()
    assert audit.actor_id == 1 and "+99999" in audit.resource

    item = client.get(f"{API}/admin/users/{uid}/ledger", headers=ADMIN).json()["items"][0]
    assert item["operator"] == ADMIN_USERNAME and item["ref_type"] == "admin"
    # members never see who adjusted
    mine = client.get(API + "/flowers/ledger", headers=h).json()["items"][0]
    assert "operator" not in mine and mine["note"] == "x"


def test_resent_adjust_with_same_request_id_grants_once(client, db):
    h = login(client, "twice")
    uid = _uid(client, h)
    rid = "3f2b9c7e-1d4a-4b8e-9f00-aa11bb22cc33"
    first = _adjust(client, uid, delta=50, request_id=rid)
    again = _adjust(client, uid, delta=50, request_id=rid)
    assert first.status_code == again.status_code == 200
    assert first.json()["flower_balance"] == again.json()["flower_balance"] == 50
    [entry] = _adjust_rows(db, uid)
    assert entry.idem_key == f"admin-adjust:{rid}"

    # a fresh id is a new adjustment
    assert _adjust(client, uid, delta=50, request_id="another-request-01").json()["flower_balance"] == 100
    # the same id for a different amount or member is refused, not silently merged
    assert _adjust(client, uid, delta=60, request_id=rid).status_code == 400
    other = _uid(client, login(client, "other"))
    assert _adjust(client, other, delta=50, request_id=rid).status_code == 400
    assert len(_adjust_rows(db, uid)) == 2 and _adjust_rows(db, other) == []
    # without an id the old behaviour stays (no key, every call counts)
    assert _adjust(client, uid, delta=1).json()["flower_balance"] == 101


@pytest.mark.parametrize("rid", ["short", "x" * 65, "has space 123", "含中文的编号12345"])
def test_request_id_is_validated(client, rid):
    uid = _uid(client, login(client, "rid"))
    assert _adjust(client, uid, delta=5, request_id=rid).status_code == 400


def test_failed_adjust_leaves_request_id_reusable(client, db):
    uid = _uid(client, login(client, "poor"))
    rid = "retry-after-error-1"
    assert _adjust(client, uid, delta=-10, request_id=rid).status_code == 400  # balance too low
    db.get(User, uid).flower_balance = 20
    db.commit()
    assert _adjust(client, uid, delta=-10, request_id=rid).json()["flower_balance"] == 10


@pytest.mark.skipif(TEST_DATABASE_URL.startswith("sqlite"), reason="needs concurrent connections")
def test_concurrent_resends_grant_once(client, db):
    uid = _uid(client, login(client, "race"))
    with ThreadPoolExecutor(4) as pool:
        codes = list(pool.map(lambda _: _adjust(client, uid, delta=7, request_id="concurrent-id-1").status_code, range(4)))
    assert codes == [200] * 4
    assert len(_adjust_rows(db, uid)) == 1 and db.get(User, uid).flower_balance == 7


# ---------- 3. share count ----------


def test_share_count_counts_distinct_non_author_viewers(client, db):
    author = login(client, "author")
    author_id = _uid(client, author)
    sid = submit(client, author).json()["id"]
    approve(client, sid)
    senders = [_uid(client, login(client, f"s{i}")) for i in range(6)]
    viewer = login(client, "viewer")
    for s in senders + [author_id]:
        assert client.post(f"{API}/submissions/{sid}/referral?sender_id={s}", headers=viewer).status_code == 200
    for s in senders:  # the author opening the work "via" others
        assert client.post(f"{API}/submissions/{sid}/referral?sender_id={s}", headers=author).status_code == 200
    assert client.get(f"{API}/submissions/{sid}").json()["share_count"] == 1
    assert db.scalars(select(WorkReferral).where(WorkReferral.viewer_id == author_id)).all() == []

    second = login(client, "viewer2")
    client.post(f"{API}/submissions/{sid}/referral?sender_id={author_id}", headers=second)
    assert client.get(f"{API}/submissions/{sid}").json()["share_count"] == 2


def test_share_count_ignores_author_rows_already_stored(client, db):
    author = login(client, "author")
    author_id = _uid(client, author)
    sid = submit(client, author).json()["id"]
    approve(client, sid)
    other = _uid(client, login(client, "other"))
    db.add(WorkReferral(work_id=sid, sender_id=other, viewer_id=author_id))  # recorded before the fix
    db.commit()
    assert client.get(f"{API}/submissions/{sid}").json()["share_count"] == 0


# ---------- 4. video links ----------


@pytest.mark.parametrize("url", [
    "https://weixin.qq.com", "https://weixin.qq.com/", "https://channels.weixin.qq.com/",
    "https://finder.video.qq.com", "https://weixin.qq.com/?from=share", "https://weixin.qq.com//",
    "https://weixin.qq.com快来看",
])
def test_bare_domain_is_not_a_video(url):
    assert normalize_video_url(url) is None


@pytest.mark.parametrize("raw", [
    "https://weixin.qq.com/sph/Glue1快来看看",
    "https://weixin.qq.com/sph/Glue1，快来看看",
    "快来看https://weixin.qq.com/sph/Glue1",
    "张阿姨的作品 https://weixin.qq.com/sph/Glue1快来看",
    "HTTPS://WEIXIN.QQ.COM/sph/Glue1/",
])
def test_text_glued_to_a_link_is_dropped(raw):
    assert normalize_video_url(raw) == "https://weixin.qq.com/sph/Glue1"


def test_glued_copy_is_a_duplicate_and_homepage_cannot_be_occupied(client):
    h = login(client, "g")
    assert submit(client, h, url="https://weixin.qq.com/sph/Glue1").status_code == 200
    r = submit(client, h, event_id=2, url="https://weixin.qq.com/sph/Glue1快来看看")
    assert r.status_code == 400
    assert submit(client, login(client, "a1"), url="https://weixin.qq.com").status_code == 400


# ---------- 5. frozen check-in keeps the day ----------


def test_frozen_checkin_does_not_burn_the_day(client, db):
    h = login(client, "fz")
    uid = _uid(client, h)
    db.get(User, uid).frozen = True
    db.commit()
    assert client.post(API + "/me/checkin", headers=h).json() == {"bonus": 0, "flower_balance": 0, "recorded": False}
    assert client.get(API + "/me/flowers/summary", headers=h).json()["today"]["checked_in"] is False

    db.get(User, uid).frozen = False  # unfrozen the same day
    db.commit()
    paid = client.post(API + "/me/checkin", headers=h).json()["bonus"]
    assert paid > 0
    assert client.get(API + "/me/flowers/summary", headers=h).json()["today"]["checked_in"] is True
    assert client.post(API + "/me/checkin", headers=h).json()["bonus"] == 0  # still once a day
