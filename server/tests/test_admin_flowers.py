import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

import app.services.likes as likes_svc
from app.models import Event, FlowerLedger, Invitation, Like, Submission, User
from app.services.flower_rules import DEFAULT_RULES
from tests.conftest import ADMIN, TEST_DATABASE_URL, approve, balance, fund, login, submit

API = "/api/v1/admin"


def _uid(client, h) -> int:
    return client.get("/api/v1/me", headers=h).json()["id"]


def _approved(client, openid="author", event_id=1):
    h = login(client, openid)
    sid = submit(client, h, event_id=event_id).json()["id"]
    approve(client, sid)
    return h, sid


def _like(client, h, sid, from_user_id=None):
    body = {} if from_user_id is None else {"from_user_id": from_user_id}
    r = client.post(f"/api/v1/submissions/{sid}/like", json=body, headers=h)
    return r


def _entries(db, reason=None, user_id=None):
    db.expire_all()
    stmt = select(FlowerLedger)
    if reason is not None:
        stmt = stmt.where(FlowerLedger.reason == reason)
    if user_id is not None:
        stmt = stmt.where(FlowerLedger.user_id == user_id)
    return db.scalars(stmt.order_by(FlowerLedger.id)).all()


def _by_key(db, idem_key):
    db.expire_all()
    return db.scalars(select(FlowerLedger).where(FlowerLedger.idem_key == idem_key)).first()


def _likes(db, sid):
    db.expire_all()
    return db.scalars(select(Like).where(Like.submission_id == sid).order_by(Like.id)).all()


def _set_user(db, uid, **values):
    user = db.get(User, uid)
    for k, v in values.items():
        setattr(user, k, v)
    db.commit()


def _invalidate(client, **body):
    body.setdefault("reason", "刷量")
    return client.post(f"{API}/likes/invalidate", json=body, headers=ADMIN)


def _restore(client, like_ids, reason="申诉成功"):
    return client.post(f"{API}/likes/restore", json={"like_ids": like_ids, "reason": reason}, headers=ADMIN)


def _event_likes(client, event_id=1) -> int:
    return client.get(f"/api/v1/events/{event_id}").json()["like_count"]


def _shared_like(client, db):
    """author's work liked by fan through sharer's link: author +1, sharer +1."""
    author, sid = _approved(client)
    sharer, fan = login(client, "sharer"), login(client, "fan")
    assert _like(client, fan, sid, from_user_id=_uid(client, sharer)).status_code == 200
    [like] = _likes(db, sid)
    return author, sharer, fan, sid, like


# ---------- rules ----------


def test_rules_get_put_versions(client):
    r = client.get(f"{API}/flower-rules", headers=ADMIN)
    assert r.status_code == 200
    body = r.json()
    assert body["version"] == 1 and body["created_by"] is None
    assert body["rules"] == DEFAULT_RULES.model_dump()
    assert {"note", "created_at"} <= set(body)

    rules = body["rules"]
    rules["upload"]["amount"] = 12
    r = client.put(f"{API}/flower-rules", json={"rules": rules, "note": "投稿奖励调到 12"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2 and r.json()["created_by"] == 1

    body = client.get(f"{API}/flower-rules", headers=ADMIN).json()
    assert body["version"] == 2 and body["created_by"] == 1 and body["note"] == "投稿奖励调到 12"
    assert body["rules"]["upload"]["amount"] == 12
    assert client.get("/api/v1/flower-rules").json()["version"] == 2

    page = client.get(f"{API}/flower-rules/versions", headers=ADMIN).json()
    assert page["total"] == 2
    assert [(v["version"], v["created_by"]) for v in page["items"]] == [(2, 1), (1, None)]
    assert client.get(f"{API}/flower-rules").status_code == 401
    assert client.put(f"{API}/flower-rules", json={"rules": rules, "note": "x"}).status_code == 401


def test_rules_put_rejects_bad(client):
    # The brief says 422; this app maps every request-validation error to 400
    # with a Chinese detail (app/errors.py), so the refusal is a 400.
    rules = DEFAULT_RULES.model_dump()
    rules["like"]["work_cap"] = 1001
    r = client.put(f"{API}/flower-rules", json={"rules": rules, "note": "太大"}, headers=ADMIN)
    assert r.status_code == 400 and r.json() == {"detail": "请求参数有误：rules.like.work_cap"}
    r = client.put(f"{API}/flower-rules", json={"rules": DEFAULT_RULES.model_dump(), "note": "  "}, headers=ADMIN)
    assert r.status_code == 400 and r.json() == {"detail": "请求参数有误：note"}
    assert client.get(f"{API}/flower-rules", headers=ADMIN).json()["version"] == 1


def test_rules_change_applies_to_new_awards(client, db):
    rules = DEFAULT_RULES.model_dump()
    rules["checkin"]["amount"] = 5
    r = client.put(f"{API}/flower-rules", json={"rules": rules, "note": "打卡 5 朵"}, headers=ADMIN)
    assert r.status_code == 200
    h = login(client, "newbie")
    r = client.post("/api/v1/me/checkin", headers=h)
    assert r.status_code == 200 and r.json() == {"bonus": 5, "flower_balance": 5, "recorded": True}
    [row] = _entries(db, "checkin", _uid(client, h))
    assert (row.delta, row.rule_version_id) == (5, 2)


# ---------- likes ----------


def test_list_submission_likes(client, db):
    author, sharer, fan, sid, like = _shared_like(client, db)
    fan2 = login(client, "fan2")
    client.patch("/api/v1/me", json={"nickname": "二号粉丝"}, headers=fan2)
    assert _like(client, fan2, sid).status_code == 200

    page = client.get(f"{API}/submissions/{sid}/likes", headers=ADMIN).json()
    assert page["total"] == 2
    newest, first = page["items"]
    assert newest["user"] == {"id": _uid(client, fan2), "nickname": "二号粉丝"}
    assert newest["sharer_id"] is None
    assert first == {
        "id": like.id, "user": {"id": _uid(client, fan), "nickname": "银龄生活家"},
        "sharer_id": _uid(client, sharer), "status": "valid", "invalid_reason": None,
        "created_at": first["created_at"],
    }
    assert _invalidate(client, like_ids=[like.id]).status_code == 200
    invalid = client.get(f"{API}/submissions/{sid}/likes", params={"status": "invalid"}, headers=ADMIN).json()
    assert [(x["id"], x["invalid_reason"]) for x in invalid["items"]] == [(like.id, "刷量")]
    valid = client.get(f"{API}/submissions/{sid}/likes", params={"status": "valid"}, headers=ADMIN).json()
    assert valid["total"] == 1
    paged = client.get(f"{API}/submissions/{sid}/likes", params={"page": 2, "page_size": 1}, headers=ADMIN).json()
    assert paged["total"] == 2 and [x["id"] for x in paged["items"]] == [like.id]
    r = client.get(f"{API}/submissions/999999/likes", headers=ADMIN)
    assert r.status_code == 404 and r.json() == {"detail": "作品不存在"}


def test_invalidate_by_ids_claws_back(client, db):
    event_before = _event_likes(client)
    author, sharer, fan, sid, like = _shared_like(client, db)
    author_id, sharer_id = _uid(client, author), _uid(client, sharer)
    assert (balance(client, author), balance(client, sharer)) == (11, 1)  # upload 10 + like 1; share 1
    owner = _by_key(db, f"like_owner:{like.id}:1")
    share = _by_key(db, f"like_share:{like.id}:1")

    r = _invalidate(client, like_ids=[like.id])
    assert r.status_code == 200, r.text
    assert r.json() == {"invalidated": 1, "clawed_back": 2}

    claws = _entries(db, "clawback")
    assert [(e.user_id, e.delta, e.idem_key, e.ref_type, e.ref_id, e.note) for e in claws] == [
        (author_id, -1, f"claw:{owner.id}", "ledger", owner.id, "点赞作废：刷量"),
        (sharer_id, -1, f"claw:{share.id}", "ledger", share.id, "点赞作废：刷量"),
    ]
    assert (balance(client, author), balance(client, sharer)) == (10, 0)
    [like] = _likes(db, sid)
    assert (like.status, like.invalid_reason, like.generation) == ("invalid", "刷量", 1)
    assert like.invalidated_at is not None
    sub = db.get(Submission, sid)
    assert (sub.like_count, sub.interaction_flowers) == (0, 0)
    assert _event_likes(client) == event_before
    assert client.get(f"/api/v1/submissions/{sid}").json()["like_count"] == 0

    # already invalid: nothing more happens
    assert _invalidate(client, like_ids=[like.id]).json() == {"invalidated": 0, "clawed_back": 0}
    assert len(_entries(db, "clawback")) == 2
    assert _event_likes(client) == event_before


def test_invalidate_shortfall_becomes_debt(client, db):
    author, sharer, fan, sid, like = _shared_like(client, db)
    sharer_id = _uid(client, sharer)
    fund(client, sharer, -1)  # the sharer already spent the share reward
    assert _invalidate(client, like_ids=[like.id]).json() == {"invalidated": 1, "clawed_back": 2}
    [claw] = _entries(db, "clawback", sharer_id)
    assert (claw.delta, claw.balance_after) == (0, 0)
    assert db.get(User, sharer_id).flower_debt == 1
    # the full reward was taken back, so the work's cap budget is freed in full
    assert db.get(Submission, sid).interaction_flowers == 0


def test_invalidate_by_user_range(client, db):
    _, s1 = _approved(client, "a1")
    _, s2 = _approved(client, "a2")
    _, s3 = _approved(client, "a3", event_id=2)
    fan, other = login(client, "fan"), login(client, "other")
    for sid in (s1, s2, s3):
        assert _like(client, fan, sid).status_code == 200
    assert _like(client, other, s2).status_code == 200
    old = _likes(db, s1)[0]
    old.created_at = datetime.now(UTC) - timedelta(days=2)
    db.commit()

    since = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    r = _invalidate(client, user_id=_uid(client, fan), since=since)
    assert r.status_code == 200 and r.json() == {"invalidated": 2, "clawed_back": 2}
    assert [lk.status for lk in _likes(db, s1)] == ["valid"]
    assert [lk.status for lk in _likes(db, s2)] == ["invalid", "valid"]  # other's like untouched
    assert [lk.status for lk in _likes(db, s3)] == ["invalid"]
    db.expire_all()
    assert [db.get(Submission, s).like_count for s in (s1, s2, s3)] == [1, 1, 0]

    # until bounds the range from above: the old like is the only one left
    until = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    r = _invalidate(client, user_id=_uid(client, fan), until=until)
    assert r.json() == {"invalidated": 1, "clawed_back": 1}
    assert [lk.status for lk in _likes(db, s1)] == ["invalid"]


def test_invalidate_requires_target(client):
    for body in ({}, {"like_ids": []}, {"since": datetime.now(UTC).isoformat()}):
        r = _invalidate(client, **body)
        assert r.status_code == 400 and r.json() == {"detail": "请指定要作废的点赞或用户"}
    r = _invalidate(client, like_ids=list(range(1, 1002)))
    assert r.status_code == 400 and r.json() == {"detail": "单次最多处理 1000 条"}
    r = _restore(client, list(range(1, 1002)))
    assert r.status_code == 400 and r.json() == {"detail": "单次最多处理 1000 条"}
    assert _invalidate(client, like_ids=[999999]).json() == {"invalidated": 0, "clawed_back": 0}
    assert client.post(f"{API}/likes/invalidate", json={"like_ids": [1], "reason": "x"}).status_code == 401


def test_invalidate_by_user_over_limit(client, db, monkeypatch):
    monkeypatch.setattr("app.services.likes.MAX_LIKE_BATCH", 1)
    _, s1 = _approved(client, "a1")
    _, s2 = _approved(client, "a2")
    fan = login(client, "fan")
    _like(client, fan, s1)
    _like(client, fan, s2)
    r = _invalidate(client, user_id=_uid(client, fan))
    assert r.status_code == 400 and r.json() == {"detail": "单次最多处理 1000 条"}
    assert all(lk.status == "valid" for lk in _likes(db, s1) + _likes(db, s2))


def test_restore_like_rewards_again(client, db):
    event_before = _event_likes(client)
    author, sharer, fan, sid, like = _shared_like(client, db)
    author_id, sharer_id = _uid(client, author), _uid(client, sharer)
    _invalidate(client, like_ids=[like.id])
    assert (balance(client, author), balance(client, sharer)) == (10, 0)

    r = _restore(client, [like.id])
    assert r.status_code == 200 and r.json() == {"restored": 1}
    [like] = _likes(db, sid)
    assert (like.status, like.generation, like.invalid_reason) == ("valid", 2, "已恢复：申诉成功")
    owner2 = _by_key(db, f"like_owner:{like.id}:2")
    share2 = _by_key(db, f"like_share:{like.id}:2")
    assert (owner2.user_id, owner2.reason, owner2.delta, owner2.ref_id) == (author_id, "like_received", 1, like.id)
    assert (share2.user_id, share2.reason, share2.delta, share2.ref_id) == (sharer_id, "share_reward", 1, like.id)
    assert owner2.rule_version_id == 1
    assert (balance(client, author), balance(client, sharer)) == (11, 1)
    sub = db.get(Submission, sid)
    assert (sub.like_count, sub.interaction_flowers) == (1, 2)
    assert _event_likes(client) == event_before + 1
    # the earlier clawbacks stand (spec: restore re-awards, never un-claws)
    assert len(_entries(db, "clawback")) == 2

    # only invalid likes are restored
    assert _restore(client, [like.id]).json() == {"restored": 0}
    assert _event_likes(client) == event_before + 1

    # a second invalidation claws back the generation-2 rewards
    assert _invalidate(client, like_ids=[like.id]).json() == {"invalidated": 1, "clawed_back": 2}
    assert _by_key(db, f"claw:{owner2.id}").delta == -1 and _by_key(db, f"claw:{share2.id}").delta == -1


def test_restore_frozen_author_or_capped_pays_nothing(client, db):
    author, sharer, fan, sid, like = _shared_like(client, db)
    author_id, sharer_id = _uid(client, author), _uid(client, sharer)
    _invalidate(client, like_ids=[like.id])
    _set_user(db, author_id, frozen=True)
    assert _restore(client, [like.id]).json() == {"restored": 1}
    assert _by_key(db, f"like_owner:{like.id}:2") is None  # frozen: no reward, no back-pay later
    assert _by_key(db, f"like_share:{like.id}:2").user_id == sharer_id
    sub = db.get(Submission, sid)
    assert (sub.like_count, sub.interaction_flowers) == (1, 1)

    # work cap: restoring into a full budget pays nothing
    _set_user(db, author_id, frozen=False)
    _invalidate(client, like_ids=[like.id])
    sub = db.get(Submission, sid)
    sub.interaction_flowers = 1000
    db.commit()
    assert _restore(client, [like.id]).json() == {"restored": 1}
    assert _by_key(db, f"like_owner:{like.id}:3") is None and _by_key(db, f"like_share:{like.id}:3") is None


def test_batch_spans_submissions(client, db):
    _, s1 = _approved(client, "a1")
    _, s2 = _approved(client, "a2", event_id=2)
    fans = [login(client, f"fan{i}") for i in range(2)]
    for h in fans:
        _like(client, h, s1)
        _like(client, h, s2)
    ids = [lk.id for lk in _likes(db, s1) + _likes(db, s2)]
    e1, e2 = _event_likes(client, 1), _event_likes(client, 2)
    assert _invalidate(client, like_ids=ids).json() == {"invalidated": 4, "clawed_back": 4}
    assert (_event_likes(client, 1), _event_likes(client, 2)) == (e1 - 2, e2 - 2)
    db.expire_all()
    assert [db.get(Submission, s).like_count for s in (s1, s2)] == [0, 0]
    assert _restore(client, ids).json() == {"restored": 4}
    assert (_event_likes(client, 1), _event_likes(client, 2)) == (e1, e2)
    assert len(_entries(db, "like_received")) == 8


# ---------- risk ----------


def test_risk_list_and_clear(client, db):
    _, flagged = _approved(client, "a1")
    _, calm = _approved(client, "a2")
    for i in range(2):
        _like(client, login(client, f"fan{i}"), flagged)
    old = _likes(db, flagged)[0]
    old.created_at = datetime.now(UTC) - timedelta(hours=2)
    sub = db.get(Submission, flagged)
    sub.risk_flag = True
    db.commit()

    page = client.get(f"{API}/risk/submissions", headers=ADMIN).json()
    assert page["total"] == 1
    [item] = page["items"]
    assert item["id"] == flagged and item["likes_last_hour"] == 1 and item["like_count"] == 2
    assert client.get(f"{API}/stats", headers=ADMIN).json()["risk_pending"] == 1

    r = client.post(f"{API}/risk/submissions/{flagged}/clear", headers=ADMIN)
    assert r.status_code == 200 and r.json()["id"] == flagged
    db.expire_all()
    assert db.get(Submission, flagged).risk_flag is False
    assert db.get(Submission, calm).risk_flag is False
    assert client.get(f"{API}/risk/submissions", headers=ADMIN).json() == {"items": [], "total": 0}
    assert client.get(f"{API}/stats", headers=ADMIN).json()["risk_pending"] == 0
    r = client.post(f"{API}/risk/submissions/999999/clear", headers=ADMIN)
    assert r.status_code == 404 and r.json() == {"detail": "作品不存在"}


# ---------- users ----------


def test_freeze_and_unfreeze(client, db):
    author, sid = _approved(client)
    uid = _uid(client, author)
    fan = login(client, "fan")
    assert [x["submission_id"] for x in client.get("/api/v1/rankings").json()] == [sid]

    r = client.post(f"{API}/users/{uid}/freeze", json={"frozen": True, "reason": "刷赞"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["frozen"] is True and r.json()["id"] == uid and "openid" in r.json()
    assert r.json()["frozen_reason"] == "刷赞"
    listed = client.get(f"{API}/users", params={"q": str(uid)}, headers=ADMIN).json()["items"]
    assert [u["frozen_reason"] for u in listed if u["id"] == uid] == ["刷赞"]
    db.expire_all()
    assert db.get(User, uid).frozen_reason == "刷赞"
    assert client.get("/api/v1/rankings").json() == []
    assert client.get("/api/v1/events/1/submissions").json()["total"] == 0
    r = _like(client, fan, sid)
    assert r.status_code == 400 and r.json() == {"detail": "该作品暂不能点赞"}
    assert client.post("/api/v1/me/checkin", headers=author).json()["bonus"] == 0

    r = client.post(f"{API}/users/{uid}/freeze", json={"frozen": False}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["frozen"] is False and r.json()["frozen_reason"] is None
    db.expire_all()
    assert db.get(User, uid).frozen_reason is None
    assert [x["submission_id"] for x in client.get("/api/v1/rankings").json()] == [sid]
    assert _like(client, fan, sid).status_code == 200
    r = client.post(f"{API}/users/999999/freeze", json={"frozen": True}, headers=ADMIN)
    assert r.status_code == 404 and r.json() == {"detail": "用户不存在"}


def test_invalidate_invitation_endpoint(client, db):
    inviter = login(client, "inviter")
    inviter_id = _uid(client, inviter)
    r = client.post("/api/v1/auth/login", json={"code": "x", "dev_openid": "new_user", "from_user_id": inviter_id})
    new_h = {"Authorization": f"Bearer {r.json()['token']}"}
    new_id = r.json()["user"]["id"]
    approve(client, submit(client, new_h).json()["id"])
    assert balance(client, inviter) == 10 and balance(client, new_h) == 10  # V2 direct inviter + ordinary upload

    page = client.get(f"{API}/invitations", params={"inviter_id": inviter_id}, headers=ADMIN).json()
    assert page["total"] == 1
    [item] = page["items"]
    assert item["inviter"]["id"] == inviter_id and item["invitee"]["id"] == new_id
    assert item["status"] == "rewarded" and item["first_submission_id"] is not None

    r = client.post(f"{API}/invitations/{new_id}/invalidate", json={"reason": "刷量"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "invalid" and r.json()["invitee"]["id"] == new_id
    assert balance(client, inviter) == 0 and balance(client, new_h) == 10
    notes = {e.note for e in _entries(db, "clawback")}
    assert notes == {"邀请作废：刷量"}
    assert db.get(Invitation, new_id).status == "invalid"
    assert client.get(f"{API}/invitations", params={"status": "invalid"}, headers=ADMIN).json()["total"] == 1
    assert client.get(f"{API}/invitations", params={"status": "pending"}, headers=ADMIN).json()["total"] == 0

    r = client.post(f"{API}/invitations/{inviter_id}/invalidate", json={"reason": "x"}, headers=ADMIN)
    assert r.status_code == 404 and r.json() == {"detail": "邀请记录不存在"}


def test_waive_debt(client, db):
    h = login(client)
    uid = _uid(client, h)
    _set_user(db, uid, flower_debt=3)
    r = client.post(f"{API}/users/{uid}/debt/waive", json={"note": "申诉通过"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["flower_debt"] == 0 and r.json()["flower_balance"] == 0
    [row] = _entries(db, "admin_adjust", uid)
    assert (row.delta, row.balance_after, row.note) == (0, 0, "豁免欠款 3 朵：申诉通过")
    db.expire_all()
    assert db.get(User, uid).flower_debt == 0
    # nothing owed: no ledger row
    assert client.post(f"{API}/users/{uid}/debt/waive", json={"note": "再来"}, headers=ADMIN).status_code == 200
    assert len(_entries(db, "admin_adjust", uid)) == 1
    r = client.post(f"{API}/users/{uid}/debt/waive", json={"note": " "}, headers=ADMIN)
    assert r.status_code == 400
    r = client.post(f"{API}/users/999999/debt/waive", json={"note": "x"}, headers=ADMIN)
    assert r.status_code == 404 and r.json() == {"detail": "用户不存在"}


# ---------- stats & events ----------


def test_stats_new_fields(client, db):
    author, sid = _approved(client)  # upload reward +10
    fan = login(client, "fan")
    _like(client, fan, sid)  # owner +1
    client.post("/api/v1/me/checkin", headers=fan)  # +2
    fund(client, fan, -1)  # negative rows don't count
    old = FlowerLedger(user_id=_uid(client, fan), delta=50, reason="admin_adjust", balance_after=51,
                       created_at=datetime.now(UTC) - timedelta(days=1, hours=1))
    db.add(old)
    db.commit()
    stats = client.get(f"{API}/stats", headers=ADMIN).json()
    assert stats == {"pending_submissions": 0, "pending_shipments": 0, "users_today": 2,
                     "flowers_today": 13, "likes_today": 1, "risk_pending": 0,
                     "refund_abnormal": 0}
    # an invalidated like is not counted
    _invalidate(client, like_ids=[_likes(db, sid)[0].id])
    assert client.get(f"{API}/stats", headers=ADMIN).json()["likes_today"] == 0


def test_event_patch_like_count_and_voting_end(client, db):
    _, sid = _approved(client)
    fan = login(client, "fan")
    ends = datetime.now(UTC) - timedelta(minutes=1)
    r = client.patch(f"{API}/events/1", json={"like_count": 5, "voting_ends_at": ends.isoformat()}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["like_count"] == 5 and r.json()["flower_count"] == 5
    db.expire_all()
    assert db.get(Event, 1).voting_ends_at is not None
    # echoed with an explicit offset, same instant
    assert datetime.fromisoformat(r.json()["voting_ends_at"]) == ends
    assert datetime.fromisoformat(r.json()["voting_ends_at"]).utcoffset() is not None
    public = client.get("/api/v1/events/1").json()
    assert datetime.fromisoformat(public["voting_ends_at"]) == ends
    listed = client.get(f"{API}/events", params={"q": "冬日全家福专场"}, headers=ADMIN).json()["items"]
    assert datetime.fromisoformat(listed[0]["voting_ends_at"]) == ends
    # a +08:00 value round-trips to the same instant
    r = client.patch(f"{API}/events/1", json={"voting_ends_at": "2030-01-02T10:30:00+08:00"}, headers=ADMIN)
    assert datetime.fromisoformat(r.json()["voting_ends_at"]) == datetime(2030, 1, 2, 2, 30, tzinfo=UTC)
    r = client.patch(f"{API}/events/1", json={"voting_ends_at": ends.isoformat()}, headers=ADMIN)
    r = _like(client, fan, sid)
    assert r.status_code == 400 and r.json() == {"detail": "本赛事已结束点赞"}
    # null reopens voting; other fields untouched
    r = client.patch(f"{API}/events/1", json={"voting_ends_at": None}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["like_count"] == 5 and r.json()["voting_ends_at"] is None
    assert client.get("/api/v1/events/1").json()["voting_ends_at"] is None
    db.expire_all()
    assert db.get(Event, 1).voting_ends_at is None
    assert _like(client, fan, sid).status_code == 200
    assert _event_likes(client) == 6
    r = client.patch(f"{API}/events/1", json={"flower_count": 9}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["like_count"] == 6  # old name is ignored


@pytest.mark.skipif(TEST_DATABASE_URL.startswith("sqlite"), reason="row-lock modes need PostgreSQL")
def test_invalidate_concurrent_with_like_does_not_deadlock(client, db, session_factory, monkeypatch):
    # A like holds its submission and the event row (like_count UPDATE) while
    # it waits for its users. A batch void on another work of the same event
    # whose author is that like's sharer must not take the user lock before
    # the event row, or the two deadlock.
    _, s_a = _approved(client, "a1")
    sharer_h, s_b = _approved(client, "a2")
    sharer_id = _uid(client, sharer_h)
    assert _like(client, login(client, "early"), s_b).status_code == 200
    [target] = _likes(db, s_b)
    fan_id = _uid(client, login(client, "fan"))

    real_lock_users = likes_svc.lock_users
    event_held = threading.Event()

    def gated(s, *ids):
        if threading.current_thread().name == "liker":
            event_held.set()  # the like now holds s_a and event 1
            time.sleep(1)  # let the batch reach its own locks
        return real_lock_users(s, *ids)

    monkeypatch.setattr(likes_svc, "lock_users", gated)
    errors = []

    def like():
        try:
            with session_factory() as s:
                likes_svc.like_submission(s, s.get(User, fan_id), s_a, sharer_id)
        except Exception as exc:  # noqa: BLE001 - surfaced by the assert below
            errors.append(exc)

    def void():
        try:
            assert event_held.wait(10)
            with session_factory() as s:
                assert likes_svc.invalidate_likes(
                    s, like_ids=[target.id], user_id=None, since=None, until=None, reason="刷量"
                ) == (1, 1)
                s.commit()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=like, name="liker"), threading.Thread(target=void, name="void")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == []
    db.expire_all()
    assert (db.get(Submission, s_a).like_count, db.get(Submission, s_b).like_count) == (1, 0)
    assert _by_key(db, f"like_share:{_likes(db, s_a)[0].id}:1").user_id == sharer_id
    assert len(_entries(db, "clawback", sharer_id)) == 1
