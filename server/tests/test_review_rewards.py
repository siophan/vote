from datetime import date, timedelta

from sqlalchemy import select

from app.models import FlowerLedger, Submission, User
from app.rules import china_day
from app.services.flower_rules import current_rules, save_rules
from tests.conftest import ADMIN, approve, balance, login, submit


def _reject(client, sid, reason="x"):
    r = client.post(
        f"/api/v1/admin/submissions/{sid}/review", json={"action": "reject", "reason": reason}, headers=ADMIN
    )
    assert r.status_code == 200, r.text


def _ledger(client, h):
    return client.get("/api/v1/flowers/ledger", headers=h).json()


def _entries(db, reason):
    db.expire_all()
    return db.scalars(select(FlowerLedger).where(FlowerLedger.reason == reason).order_by(FlowerLedger.id)).all()


def _set_day(monkeypatch, day: date):
    """Pretend submissions are uploaded on China day `day`: create_submission
    stamps Submission.upload_day via its module-level `china_day`, the only
    clock that on_approved's day grouping depends on."""
    monkeypatch.setattr("app.services.submissions.china_day", lambda: day)


def test_new_user_starts_at_zero(client):
    h = login(client)
    assert balance(client, h) == 0
    assert _ledger(client, h)["items"] == []


def test_enroll_gives_no_bonus(client):
    h = login(client)
    before = client.get("/api/v1/events/1").json()["participant_count"]
    r = client.post("/api/v1/events/1/enroll", headers=h).json()
    assert r["bonus"] == 0 and r["participant_count"] == before + 1 and r["flower_balance"] == 0


def test_approve_awards_upload_reward(client):
    h = login(client)
    sid = submit(client, h).json()["id"]
    approve(client, sid)
    assert balance(client, h) == 10
    items = _ledger(client, h)["items"]
    assert len(items) == 1
    assert items[0]["reason"] == "upload_reward" and items[0]["reason_text"] == "投稿奖励" and items[0]["delta"] == 10


def test_upload_reward_daily_limit(client):
    h = login(client)
    sids = [submit(client, h, event_id=e).json()["id"] for e in (1, 2, 3, 4)]
    for sid in sids:
        approve(client, sid)
    assert balance(client, h) == 30
    assert len(_ledger(client, h)["items"]) == 3
    assert client.get(f"/api/v1/submissions/{sids[3]}", headers=h).json()["status"] == "approved"


def test_upload_limit_by_upload_day_not_review_day(client, db, monkeypatch):
    h = login(client)
    day1 = china_day()
    day2 = day1 + timedelta(days=1)
    _set_day(monkeypatch, day1)
    day1_ids = [submit(client, h, event_id=e).json()["id"] for e in (1, 2, 3)]
    _set_day(monkeypatch, day2)
    day2_id = submit(client, h, event_id=4).json()["id"]
    # everything is reviewed "today": the limit still follows the upload day
    for sid in [*day1_ids, day2_id]:
        approve(client, sid)
    rewards = _entries(db, "upload_reward")
    assert len(rewards) == 4 and sum(e.delta for e in rewards) == 40
    assert {s.upload_day for s in db.scalars(select(Submission))} == {day1, day2}


def test_reject_after_approve_claws_back_and_frees_slot(client, db):
    h = login(client)
    sids = [submit(client, h, event_id=e).json()["id"] for e in (1, 2, 3, 4)]
    for sid in sids[:3]:
        approve(client, sid)
    assert balance(client, h) == 30
    _reject(client, sids[0])
    assert balance(client, h) == 20
    db.expire_all()
    assert db.get(Submission, sids[0]).upload_rewarded is False
    assert [e.delta for e in _entries(db, "clawback")] == [-10]
    approve(client, sids[3])  # the freed slot pays out
    assert balance(client, h) == 30


def test_reject_of_never_approved_or_unrewarded_changes_nothing(client, db):
    h = login(client)
    sids = [submit(client, h, event_id=e).json()["id"] for e in (1, 2, 3, 4)]
    for sid in sids:
        approve(client, sid)  # the 4th gets no reward
    _reject(client, sids[3])
    assert balance(client, h) == 30 and _entries(db, "clawback") == []
    pending = submit(client, h, event_id=5).json()["id"]
    _reject(client, pending)
    assert balance(client, h) == 30 and _entries(db, "clawback") == []


def test_reapprove_awards_again(client, db):
    h = login(client)
    sid = submit(client, h).json()["id"]
    approve(client, sid)
    _reject(client, sid)
    assert balance(client, h) == 0
    approve(client, sid)
    assert balance(client, h) == 10
    assert len(_entries(db, "upload_reward")) == 2
    assert db.get(Submission, sid).upload_rewarded is True
    # rejecting an already rejected submission claws back nothing more
    _reject(client, sid)
    _reject(client, sid)
    assert balance(client, h) == 0 and len(_entries(db, "clawback")) == 2  # one per reward


def test_clawback_beyond_balance_becomes_debt(client, db):
    h = login(client)
    sid = submit(client, h).json()["id"]
    approve(client, sid)
    uid = client.get("/api/v1/me", headers=h).json()["id"]
    client.post(f"/api/v1/admin/users/{uid}/flowers", json={"delta": -10, "note": "spent"}, headers=ADMIN)
    _reject(client, sid)
    db.expire_all()
    user = db.get(User, uid)
    assert user.flower_balance == 0 and user.flower_debt == 10


def test_daily_limit_lowered_midday(client, db):
    h = login(client)
    sids = [submit(client, h, event_id=e).json()["id"] for e in (1, 2, 3)]
    approve(client, sids[0])
    approve(client, sids[1])
    _, rules = current_rules(db)
    save_rules(db, rules.model_copy(update={"upload": rules.upload.model_copy(update={"daily_limit": 1})}), "lower", None)
    db.commit()
    approve(client, sids[2])
    assert balance(client, h) == 20
    assert len(_entries(db, "upload_reward")) == 2


def test_frozen_user_cannot_submit(client, db):
    h = login(client)
    uid = client.get("/api/v1/me", headers=h).json()["id"]
    db.get(User, uid).frozen = True
    db.commit()
    r = submit(client, h)
    assert r.status_code == 400 and r.json()["detail"] == "账号已被冻结，暂不能投稿"
    assert db.scalars(select(Submission)).first() is None


def test_frozen_author_gets_no_reward_on_approval(client, db):
    h = login(client)
    sid = submit(client, h).json()["id"]
    uid = client.get("/api/v1/me", headers=h).json()["id"]
    db.get(User, uid).frozen = True
    db.commit()
    approve(client, sid)
    assert balance(client, h) == 0
    db.expire_all()
    assert db.get(Submission, sid).upload_rewarded is False


def test_approving_an_approved_work_again_pays_nothing_withheld_while_frozen(client, db):
    # Spec: rewards withheld while frozen are not paid after unfreezing. A
    # second approve of an already approved work is not a new approval.
    h = login(client)
    uid = client.get("/api/v1/me", headers=h).json()["id"]
    sid = submit(client, h).json()["id"]
    client.post(f"/api/v1/admin/users/{uid}/freeze", json={"frozen": True, "reason": "x"}, headers=ADMIN)
    approve(client, sid)
    client.post(f"/api/v1/admin/users/{uid}/freeze", json={"frozen": False}, headers=ADMIN)
    approve(client, sid, feed_token="tok-new")
    assert balance(client, h) == 0
    assert _entries(db, "upload_reward") == []
    assert db.get(Submission, sid).feed_token == "token/tok-new"  # the fields still update


def test_approving_an_approved_work_again_does_not_reward_twice(client, db):
    h = login(client)
    sid = submit(client, h).json()["id"]
    approve(client, sid)
    approve(client, sid)
    assert balance(client, h) == 10 and len(_entries(db, "upload_reward")) == 1
