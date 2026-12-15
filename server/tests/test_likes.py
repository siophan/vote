import threading
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

import app.services.likes as likes_svc
from app.models import Event, FlowerLedger, Like, Submission, User
from app.services.flower_rules import current_rules, save_rules
from tests.conftest import ADMIN, TEST_DATABASE_URL, approve, login, submit

DAY = date(2026, 12, 1)


def _uid(client, h) -> int:
    return client.get("/api/v1/me", headers=h).json()["id"]


def _approved(client, openid="author", event_id=1, title="作品"):
    h = login(client, openid)
    sid = submit(client, h, event_id=event_id, title=title).json()["id"]
    approve(client, sid)
    return h, sid


def _like(client, h, sid, from_user_id=None):
    body = {} if from_user_id is None else {"from_user_id": from_user_id}
    return client.post(f"/api/v1/submissions/{sid}/like", json=body, headers=h)


def _entries(db, reason, user_id=None):
    db.expire_all()
    stmt = select(FlowerLedger).where(FlowerLedger.reason == reason)
    if user_id is not None:
        stmt = stmt.where(FlowerLedger.user_id == user_id)
    return db.scalars(stmt.order_by(FlowerLedger.id)).all()


def _likes(db, sid):
    db.expire_all()
    return db.scalars(select(Like).where(Like.submission_id == sid).order_by(Like.id)).all()


def _set_day(monkeypatch, day: date):
    monkeypatch.setattr("app.services.likes.china_day", lambda now=None: day)


def _set_rules(db, section: str, **values):
    _, rules = current_rules(db)
    part = getattr(rules, section).model_copy(update=values)
    save_rules(db, rules.model_copy(update={section: part}), "test", None)
    db.commit()


def _set_user(db, uid, **values):
    user = db.get(User, uid)
    for k, v in values.items():
        setattr(user, k, v)
    db.commit()


def test_like_rewards_owner_and_counts(client, db, monkeypatch):
    _set_day(monkeypatch, DAY)
    author, sid = _approved(client)
    fan = login(client, "fan")
    event_before = client.get("/api/v1/events/1").json()["like_count"]
    r = _like(client, fan, sid)
    assert r.status_code == 200, r.text
    assert r.json() == {"already_liked": False, "like_count": 1, "liker_bonus": 0, "flower_balance": 0}

    [like] = _likes(db, sid)
    author_id, fan_id = _uid(client, author), _uid(client, fan)
    assert (like.user_id, like.author_id, like.event_id, like.sharer_id) == (fan_id, author_id, 1, None)
    assert (like.day, like.status, like.generation) == (DAY, "valid", 1)
    [owner] = _entries(db, "like_received")
    assert (owner.user_id, owner.delta, owner.idem_key) == (author_id, 1, f"like_owner:{like.id}:1")
    assert (owner.ref_type, owner.ref_id) == ("like", like.id)
    assert owner.rule_version_id is not None

    sub = db.get(Submission, sid)
    assert sub.like_count == 1 and sub.interaction_flowers == 1 and sub.last_like_at is not None
    assert client.get("/api/v1/me", headers=author).json()["received_like_count"] == 1
    assert client.get("/api/v1/events/1").json()["like_count"] == event_before + 1
    seen = client.get(f"/api/v1/submissions/{sid}", headers=fan).json()
    assert seen["like_count"] == 1 and seen["liked"] is True
    assert client.get(f"/api/v1/submissions/{sid}").json()["liked"] is False
    assert client.get("/api/v1/flowers/ledger", headers=author).json()["items"][0]["reason_text"] == "作品获赞"


def test_like_twice_is_idempotent(client, db):
    author, sid = _approved(client)
    fan = login(client, "fan")
    event_before = client.get("/api/v1/events/1").json()["like_count"]
    assert _like(client, fan, sid).json()["already_liked"] is False
    r = client.post(f"/api/v1/submissions/{sid}/like", headers=fan)  # the body is optional
    assert r.status_code == 200
    assert r.json() == {"already_liked": True, "like_count": 1, "liker_bonus": 0, "flower_balance": 0}
    assert len(_likes(db, sid)) == 1
    assert [e.delta for e in _entries(db, "like_received")] == [1]
    assert client.get("/api/v1/events/1").json()["like_count"] == event_before + 1


def test_cannot_like_own_or_pending(client, db):
    author, sid = _approved(client)
    r = _like(client, author, sid)
    assert r.status_code == 400 and r.json() == {"detail": "不能给自己的作品点赞"}

    fan = login(client, "fan")
    pending = submit(client, author, event_id=2).json()["id"]
    r = _like(client, fan, pending)
    assert r.status_code == 400 and r.json() == {"detail": "作品审核通过后才能点赞"}
    rejected = submit(client, author, event_id=3).json()["id"]
    client.post(f"/api/v1/admin/submissions/{rejected}/review", json={"action": "reject"}, headers=ADMIN)
    r = _like(client, fan, rejected)
    assert r.status_code == 400 and r.json() == {"detail": "作品审核通过后才能点赞"}

    assert _like(client, fan, 999999).status_code == 404
    assert client.post(f"/api/v1/submissions/{sid}/like", json={}).status_code == 401

    _set_user(db, _uid(client, fan), frozen=True)
    r = _like(client, fan, sid)
    assert r.status_code == 400 and r.json() == {"detail": "账号已被冻结，暂不能点赞"}

    assert _likes(db, sid) == [] and _likes(db, pending) == [] and _entries(db, "like_received") == []


def test_liker_reward_every_two_capped(client, db, monkeypatch):
    _set_day(monkeypatch, DAY)
    sids = [_approved(client, f"author{i}")[1] for i in range(14)]
    fan = login(client, "fan")
    fan_id = _uid(client, fan)
    bonuses = [_like(client, fan, sid).json()["liker_bonus"] for sid in sids[:12]]
    assert bonuses == [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 0]
    given = _entries(db, "like_given", fan_id)
    assert sum(e.delta for e in given) == 5
    assert [e.idem_key for e in given] == [f"liker:{fan_id}:{DAY}:{n}" for n in range(1, 6)]
    assert all(e.ref_type == "like" for e in given)
    # a new China day starts a fresh allowance
    _set_day(monkeypatch, DAY + timedelta(days=1))
    assert [_like(client, fan, sid).json()["liker_bonus"] for sid in sids[12:]] == [0, 1]
    assert _entries(db, "like_given", fan_id)[-1].idem_key == f"liker:{fan_id}:{DAY + timedelta(days=1)}:1"


def test_share_reward(client, db):
    author, sid = _approved(client)
    sharer, fan = login(client, "sharer"), login(client, "fan")
    sharer_id = _uid(client, sharer)
    assert _like(client, fan, sid, from_user_id=sharer_id).status_code == 200
    [like] = _likes(db, sid)
    assert like.sharer_id == sharer_id
    [share] = _entries(db, "share_reward")
    assert (share.user_id, share.delta, share.idem_key) == (sharer_id, 1, f"like_share:{like.id}:1")
    assert (share.ref_type, share.ref_id) == ("like", like.id)
    assert db.get(Submission, sid).interaction_flowers == 2
    assert client.get("/api/v1/flowers/ledger", headers=sharer).json()["items"][0]["reason_text"] == "分享奖励"


def test_bad_sharer_ignored(client, db):
    fan = login(client, "fan")
    frozen = login(client, "frozen_sharer")
    _set_user(db, _uid(client, frozen), frozen=True)
    cases = []
    for i, kind in enumerate(["self", "author", "missing", "frozen"]):
        author, sid = _approved(client, f"author{i}")
        from_id = {"self": _uid(client, fan), "author": _uid(client, author), "missing": 999999,
                   "frozen": _uid(client, frozen)}[kind]
        r = _like(client, fan, sid, from_user_id=from_id)
        assert r.status_code == 200, (kind, r.text)
        cases.append(sid)
    assert all(_likes(db, sid)[0].sharer_id is None for sid in cases)
    assert _entries(db, "share_reward") == []


def test_work_cap_owner_first(client, db):
    # Spec §5 step 5, per like: the owner reward first, then the share reward
    # from what is left under work_cap. With a cap of 3 the first like pays
    # owner 1 + sharer 1, the second pays only the owner (the last unit goes
    # to the owner), later likes pay nothing but still count.
    _set_rules(db, "like", work_cap=3)
    author, sid = _approved(client)
    sharer = login(client, "sharer")
    sharer_id, author_id = _uid(client, sharer), _uid(client, author)
    for i in range(5):
        assert _like(client, login(client, f"fan{i}"), sid, from_user_id=sharer_id).status_code == 200
    likes = _likes(db, sid)
    owner = _entries(db, "like_received", author_id)
    shares = _entries(db, "share_reward", sharer_id)
    assert [e.idem_key for e in owner] == [f"like_owner:{likes[0].id}:1", f"like_owner:{likes[1].id}:1"]
    assert [e.idem_key for e in shares] == [f"like_share:{likes[0].id}:1"]
    sub = db.get(Submission, sid)
    assert sub.interaction_flowers == 3 and sub.like_count == 5
    assert all(like.sharer_id == sharer_id for like in likes)


def test_voting_closed(client, db):
    _, sid = _approved(client)
    fan, other = login(client, "fan"), login(client, "other")
    event = db.get(Event, 1)
    event.voting_ends_at = datetime.now(UTC) + timedelta(hours=1)
    db.commit()
    assert _like(client, fan, sid).status_code == 200
    event.voting_ends_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    r = _like(client, other, sid)
    assert r.status_code == 400 and r.json() == {"detail": "本赛事已结束点赞"}
    assert len(_likes(db, sid)) == 1


def test_frozen_author_hidden_and_unlikeable(client, db):
    author, sid = _approved(client)
    _, visible = _approved(client, "author2")
    fan = login(client, "fan")
    _set_user(db, _uid(client, author), frozen=True)
    r = _like(client, fan, sid)
    assert r.status_code == 400 and r.json() == {"detail": "该作品暂不能点赞"}
    assert _likes(db, sid) == []
    assert [x["submission_id"] for x in client.get("/api/v1/rankings").json()] == [visible]
    listing = client.get("/api/v1/events/1/submissions").json()
    assert [x["id"] for x in listing["items"]] == [visible] and listing["total"] == 1
    # unfreezing restores it
    _set_user(db, _uid(client, author), frozen=False)
    assert client.get("/api/v1/events/1/submissions").json()["total"] == 2
    assert _like(client, fan, sid).status_code == 200


def test_burst_sets_risk_flag(client, db):
    _set_rules(db, "risk", burst_likes=3)
    _, sid = _approved(client)
    for i in range(3):
        db.expire_all()
        assert db.get(Submission, sid).risk_flag is False
        assert _like(client, login(client, f"fan{i}"), sid).status_code == 200
    db.expire_all()
    assert db.get(Submission, sid).risk_flag is True
    # flag only: the third like was still rewarded
    assert len(_entries(db, "like_received")) == 3


def test_event_ranking_order(client):
    _, s1 = _approved(client, "a")
    _, s2 = _approved(client, "b")
    _, s3 = _approved(client, "c")
    _, other_event = _approved(client, "d", event_id=2)
    fans = [login(client, f"fan{i}") for i in range(2)]
    _like(client, fans[0], s2)
    _like(client, fans[1], s2)
    _like(client, fans[0], s3)
    _like(client, fans[0], other_event)
    page = client.get("/api/v1/events/1/submissions", headers=fans[1]).json()
    assert page["total"] == 3
    assert [(x["id"], x["rank"], x["like_count"]) for x in page["items"]] == [(s2, 1, 2), (s3, 2, 1), (s1, 3, 0)]
    assert [x["liked"] for x in page["items"]] == [True, False, False]
    page2 = client.get("/api/v1/events/1/submissions", params={"page": 2, "page_size": 2}).json()
    assert [(x["id"], x["rank"], x["liked"]) for x in page2["items"]] == [(s1, 3, False)]


def test_rankings_event_filter(client):
    _, s1 = _approved(client, "a", event_id=1)
    _, s2 = _approved(client, "b", event_id=2)
    _, s3 = _approved(client, "c", event_id=1)
    fan = login(client, "fan")
    _like(client, fan, s2)
    _like(client, fan, s3)
    _like(client, login(client, "fan2"), s2)
    rows = client.get("/api/v1/rankings").json()
    assert [(r["submission_id"], r["rank"], r["like_count"]) for r in rows] == [(s2, 1, 2), (s3, 2, 1), (s1, 3, 0)]
    rows = client.get("/api/v1/rankings", params={"event_id": 1}).json()
    assert [(r["submission_id"], r["rank"]) for r in rows] == [(s3, 1), (s1, 2)]
    assert client.get("/api/v1/rankings", params={"event_id": 3}).json() == []


def test_legacy_flowers_endpoint_and_alias(client):
    _, sid = _approved(client)
    fan = login(client, "fan")
    r = client.post(f"/api/v1/submissions/{sid}/flowers", json={"count": 1}, headers=fan)
    assert r.status_code == 400 and r.json() == {"detail": "送花已升级为点赞，请更新小程序到最新版本"}
    _like(client, fan, sid)
    sub = client.get(f"/api/v1/submissions/{sid}").json()
    assert sub["flower_count"] == sub["like_count"] == 1
    [row] = client.get("/api/v1/rankings").json()
    assert row["flower_count"] == row["like_count"] == 1
    [item] = client.get("/api/v1/events/1/submissions").json()["items"]
    assert item["flower_count"] == item["like_count"] == 1


@pytest.mark.skipif(TEST_DATABASE_URL.startswith("sqlite"), reason="row-lock modes need PostgreSQL")
def test_concurrent_likes_do_not_deadlock(client, db, session_factory, monkeypatch):
    # INSERT likes takes FOR KEY SHARE on the referenced users / submission
    # rows; the explicit locks taken afterwards must not conflict with that.
    _, sid = _approved(client)
    fan_ids = [_uid(client, login(client, f"fan{i}")) for i in range(2)]
    real_lock = likes_svc.lock_submission
    barrier = threading.Barrier(2, timeout=10)

    def gated(s, submission_id):
        barrier.wait()  # both like rows are inserted before either takes the lock
        return real_lock(s, submission_id)

    monkeypatch.setattr(likes_svc, "lock_submission", gated)
    results, errors = [], []

    def run(uid):
        try:
            with session_factory() as s:
                results.append(likes_svc.like_submission(s, s.get(User, uid), sid, None))
        except Exception as exc:  # noqa: BLE001 - surfaced by the assert below
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(uid,)) for uid in fan_ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == []
    assert sorted(r.like_count for r in results) == [1, 2]
    db.expire_all()
    assert db.get(Submission, sid).like_count == 2
    assert len(_entries(db, "like_received")) == 2


def _review(client, sid, action, **extra):
    r = client.post(f"/api/v1/admin/submissions/{sid}/review", json={"action": action, **extra}, headers=ADMIN)
    assert r.status_code == 200, r.text


def _balance(db, uid):
    db.expire_all()
    user = db.get(User, uid)
    return user.flower_balance, user.flower_debt


def test_reject_after_approve_claws_back_like_rewards_and_resubmission_pays_one_round(client, db):
    # Rejecting an approved work takes back what its likes paid the author and
    # sharers (as with the upload reward); the likers' own rewards stay. Since
    # rejection frees the link, the same video can come back as a new work, but
    # its likes then pay only the one round that is live.
    url = "https://weixin.qq.com/sph/SameVideo999"
    author = login(client, "author")
    author_id = _uid(client, author)
    sharer = login(client, "sharer")
    sharer_id = _uid(client, sharer)
    fans = [login(client, f"fan{i}") for i in range(3)]
    s1 = submit(client, author, url=url).json()["id"]
    approve(client, s1, feed_token="tok-same")
    for fan in fans:
        assert _like(client, fan, s1, from_user_id=sharer_id).status_code == 200
    assert _balance(db, author_id) == (13, 0) and _balance(db, sharer_id) == (3, 0)
    # the author spent 5 of it, so part of the clawback becomes debt
    client.post(f"/api/v1/admin/users/{author_id}/flowers", json={"delta": -5, "note": "spent"}, headers=ADMIN)
    _review(client, s1, "reject", reason="x")
    assert _balance(db, author_id) == (0, 5)
    assert _balance(db, sharer_id) == (0, 0)
    assert db.get(Submission, s1).interaction_flowers == 0
    assert len(_entries(db, "clawback")) == 7  # upload + 3 owner + 3 share
    s2 = submit(client, author, url=url).json()["id"]
    approve(client, s2, feed_token="tok-same")
    for fan in fans:
        assert _like(client, fan, s2, from_user_id=sharer_id).status_code == 200
    # 10 upload + 3 likes earned again, minus the 5 still owed
    assert _balance(db, author_id) == (8, 0) and _balance(db, sharer_id) == (3, 0)


def test_reapprove_after_reject_pays_like_rewards_again(client, db):
    author, sid = _approved(client)
    author_id = _uid(client, author)
    sharer = login(client, "sharer")
    sharer_id = _uid(client, sharer)
    for i in range(2):
        assert _like(client, login(client, f"fan{i}"), sid, from_user_id=sharer_id).status_code == 200
    _review(client, sid, "reject", reason="x")
    assert _balance(db, author_id) == (0, 0) and _balance(db, sharer_id) == (0, 0)
    _review(client, sid, "reject", reason="again")  # nothing more to take back
    assert len(_entries(db, "clawback")) == 5  # upload + 2 owner + 2 share
    approve(client, sid)
    assert _balance(db, author_id) == (12, 0) and _balance(db, sharer_id) == (2, 0)
    likes = _likes(db, sid)
    assert [lk.generation for lk in likes] == [2, 2]
    assert db.get(Submission, sid).interaction_flowers == 4
    # the re-paid rewards are the live generation: voiding a like takes them back
    r = client.post("/api/v1/admin/likes/invalidate", json={"like_ids": [likes[0].id], "reason": "fake"}, headers=ADMIN)
    assert r.json() == {"invalidated": 1, "clawed_back": 2}
    assert _balance(db, author_id) == (11, 0) and _balance(db, sharer_id) == (1, 0)
