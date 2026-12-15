from datetime import date, timedelta

from sqlalchemy import select

from app.models import CreationDay, FlowerLedger, Submission, User
from app.services.streaks import current_streak
from tests.conftest import ADMIN, approve, login, submit
from tests.test_review_rewards import _set_day

D0 = date(2026, 3, 1)


def _day(n: int) -> date:
    """Upload day n (1-based) of the scenario."""
    return D0 + timedelta(days=n - 1)


def _submit_on(client, monkeypatch, h, n: int, event_id: int = 1) -> int:
    _set_day(monkeypatch, _day(n))
    r = submit(client, h, event_id=event_id)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _reject(client, sid):
    r = client.post(
        f"/api/v1/admin/submissions/{sid}/review", json={"action": "reject", "reason": "x"}, headers=ADMIN
    )
    assert r.status_code == 200, r.text


def _streak_by_day(db) -> dict[date, int]:
    """Streak bonus paid per upload day, via the submission each entry references."""
    db.expire_all()
    paid: dict[date, int] = {}
    for e in db.scalars(select(FlowerLedger).where(FlowerLedger.reason == "streak_bonus")):
        assert e.ref_type == "submission"
        day = db.get(Submission, e.ref_id).upload_day
        paid[day] = paid.get(day, 0) + e.delta
    return paid


def _days(db) -> dict[date, int]:
    db.expire_all()
    return {r.day: r.streak_pos for r in db.scalars(select(CreationDay).order_by(CreationDay.day))}


def test_streak_ladder_seven_days(client, db, monkeypatch):
    h = login(client)
    for n in range(1, 8):
        approve(client, _submit_on(client, monkeypatch, h, n))
    paid = _streak_by_day(db)
    assert [paid.get(_day(n), 0) for n in range(1, 8)] == [0, 3, 5, 5, 5, 8, 28]
    assert sum(paid.values()) == 54
    assert _days(db) == {_day(n): n for n in range(1, 8)}
    assert {r.awarded for r in db.scalars(select(CreationDay))} == {0, 3, 5, 8, 28}


def test_second_cycle_restarts(client, db, monkeypatch):
    h = login(client)
    for n in range(1, 10):
        approve(client, _submit_on(client, monkeypatch, h, n))
    paid = _streak_by_day(db)
    assert _day(8) not in paid
    assert paid[_day(9)] == 3
    assert sum(paid.values()) == 54 + 3
    assert _days(db)[_day(9)] == 9


def test_break_resets(client, db, monkeypatch):
    h = login(client)
    for n in (1, 2, 4):
        approve(client, _submit_on(client, monkeypatch, h, n))
    assert _days(db) == {_day(1): 1, _day(2): 2, _day(4): 1}
    assert _streak_by_day(db) == {_day(2): 3}


def test_two_approvals_same_day_count_once(client, db, monkeypatch):
    h = login(client)
    approve(client, _submit_on(client, monkeypatch, h, 1))
    first = _submit_on(client, monkeypatch, h, 2, event_id=1)
    second = _submit_on(client, monkeypatch, h, 2, event_id=2)
    approve(client, first)
    approve(client, second)
    approve(client, second)  # re-approving an approved submission pays nothing more
    assert _days(db) == {_day(1): 1, _day(2): 2}
    assert db.get(CreationDay, (db.get(Submission, first).user_id, _day(2))).submission_id == first
    assert _streak_by_day(db) == {_day(2): 3}


def test_late_review_backfills(client, db, monkeypatch):
    h = login(client)
    s1 = _submit_on(client, monkeypatch, h, 1)
    s2 = _submit_on(client, monkeypatch, h, 2)
    s3 = _submit_on(client, monkeypatch, h, 3)
    approve(client, s2)
    approve(client, s3)
    assert _days(db) == {_day(2): 1, _day(3): 2}
    assert _streak_by_day(db) == {_day(3): 3}
    approve(client, s1)  # day 2 becomes pos 2 (+3), day 3 pos 3 (5 - 3 already paid = +2)
    assert _days(db) == {_day(1): 1, _day(2): 2, _day(3): 3}
    assert _streak_by_day(db) == {_day(2): 3, _day(3): 5}
    db.expire_all()
    deltas = [e.delta for e in db.scalars(
        select(FlowerLedger).where(FlowerLedger.reason == "streak_bonus").order_by(FlowerLedger.id)
    )]
    assert deltas == [3, 3, 2]


def test_reject_removes_day_without_clawback(client, db, monkeypatch):
    h = login(client)
    s1 = _submit_on(client, monkeypatch, h, 1)
    s2 = _submit_on(client, monkeypatch, h, 2)
    approve(client, s1)
    approve(client, s2)
    assert _streak_by_day(db) == {_day(2): 3}
    _reject(client, s1)
    assert _days(db) == {_day(2): 1}
    assert _streak_by_day(db) == {_day(2): 3}
    db.expire_all()
    clawed = db.scalars(select(FlowerLedger).where(FlowerLedger.reason == "clawback")).all()
    assert [e.delta for e in clawed] == [-10]  # only the upload reward of s1
    row = db.scalars(select(CreationDay)).one()
    assert row.awarded == 3  # already-paid bonus stays recorded
    # re-approving day 1 restores pos 2 for day 2 without paying day 2 again
    approve(client, s1)
    assert _days(db) == {_day(1): 1, _day(2): 2}
    assert _streak_by_day(db) == {_day(2): 3}


def test_reject_keeps_day_with_other_approved_submission(client, db, monkeypatch):
    h = login(client)
    approve(client, _submit_on(client, monkeypatch, h, 1))
    a = _submit_on(client, monkeypatch, h, 2, event_id=1)
    b = _submit_on(client, monkeypatch, h, 2, event_id=2)
    approve(client, a)
    approve(client, b)
    _reject(client, a)
    assert _days(db) == {_day(1): 1, _day(2): 2}
    uid = db.get(Submission, a).user_id
    assert db.get(CreationDay, (uid, _day(2))).submission_id == b
    _reject(client, b)
    assert _days(db) == {_day(1): 1}
    assert _streak_by_day(db) == {_day(2): 3}


def test_rejected_then_deleted_day_repaid_by_key_not_twice(client, db, monkeypatch):
    """Deleting a day loses its `awarded`; the idem key still stops a second payment."""
    h = login(client)
    approve(client, _submit_on(client, monkeypatch, h, 1))
    s2 = _submit_on(client, monkeypatch, h, 2)
    approve(client, s2)
    _reject(client, s2)
    approve(client, s2)
    assert _streak_by_day(db) == {_day(2): 3}
    uid = db.get(Submission, s2).user_id
    assert db.get(CreationDay, (uid, _day(2))).awarded == 3


def test_readded_day_at_higher_position_only_tops_up(client, db, monkeypatch):
    """Day 6 is paid 5 at pos 3, rejected (row deleted), earlier days are
    approved late, then day 6 comes back at pos 6 (target 8): it gets 3 more,
    not a fresh 8."""
    h = login(client)
    for n in (4, 5):
        approve(client, _submit_on(client, monkeypatch, h, n))
    s6 = _submit_on(client, monkeypatch, h, 6)
    approve(client, s6)
    assert _streak_by_day(db)[_day(6)] == 5
    _reject(client, s6)
    for n in (1, 2, 3):
        approve(client, _submit_on(client, monkeypatch, h, n))
    approve(client, s6)
    assert _days(db) == {_day(n): n for n in range(1, 7)}
    assert _streak_by_day(db) == {_day(2): 3, _day(3): 5, _day(4): 5, _day(5): 5, _day(6): 8}
    uid = db.get(Submission, s6).user_id
    assert db.get(CreationDay, (uid, _day(6))).awarded == 8


def test_frozen_author_keeps_positions_but_forfeits_bonus(client, db, monkeypatch):
    h = login(client)
    approve(client, _submit_on(client, monkeypatch, h, 1))
    s2 = _submit_on(client, monkeypatch, h, 2)
    uid = db.get(Submission, s2).user_id
    db.get(User, uid).frozen = True
    db.commit()
    approve(client, s2)
    assert _days(db) == {_day(1): 1, _day(2): 2}
    assert _streak_by_day(db) == {}


def test_current_streak(db):
    user = User(openid="streak_u", nickname="u")
    db.add(user)
    db.flush()
    sub = Submission(user_id=user.id, event_id=1, title="t", video_url="https://weixin.qq.com/sph/s1")
    db.add(sub)
    db.flush()
    assert current_streak(db, user.id, _day(3)) == 0
    for n, pos in ((1, 1), (2, 2)):
        db.add(CreationDay(user_id=user.id, day=_day(n), submission_id=sub.id, streak_pos=pos))
    db.flush()
    assert current_streak(db, user.id, _day(2)) == 2  # last day is today
    assert current_streak(db, user.id, _day(3)) == 2  # last day is yesterday
    assert current_streak(db, user.id, _day(4)) == 0  # the day before yesterday: broken


def test_late_first_day_of_eight_pays_one_cycle(client, db, monkeypatch):
    """Days 2-8 approved first (day 8 is paid the cycle bonus at pos 7), then
    day 1: day 8 moves to pos 8 and keeps its 28, so day 7 must not be paid
    another cycle bonus. The run is worth 54, as when approved in order."""
    h = login(client)
    sids = {n: _submit_on(client, monkeypatch, h, n) for n in range(1, 9)}
    for n in range(2, 9):
        approve(client, sids[n])
    assert sum(_streak_by_day(db).values()) == 54
    approve(client, sids[1])
    assert _days(db) == {_day(n): n for n in range(1, 9)}
    assert sum(_streak_by_day(db).values()) == 54
    # the next day still earns its own bonus (pos 9 = cycle day 2)
    approve(client, _submit_on(client, monkeypatch, h, 9))
    assert sum(_streak_by_day(db).values()) == 54 + 3


def test_reject_then_reapprove_middle_day_pays_cycle_once(client, db, monkeypatch):
    """In order d1-d8 (54), reject d2 (d3-d8 become pos 1-6), approve d9 (pos 7),
    re-approve d2: nine consecutive days, worth 54 + 3 as in order."""
    h = login(client)
    sids = {n: _submit_on(client, monkeypatch, h, n) for n in range(1, 9)}
    for n in range(1, 9):
        approve(client, sids[n])
    assert sum(_streak_by_day(db).values()) == 54
    _reject(client, sids[2])
    approve(client, _submit_on(client, monkeypatch, h, 9))
    approve(client, sids[2])
    assert _days(db) == {_day(n): n for n in range(1, 10)}
    assert sum(_streak_by_day(db).values()) == 54 + 3


def test_two_cycles_in_order(client, db, monkeypatch):
    h = login(client)
    for n in range(1, 15):
        approve(client, _submit_on(client, monkeypatch, h, n))
    paid = _streak_by_day(db)
    assert paid[_day(7)] == 28 and paid[_day(14)] == 28 and _day(8) not in paid
    assert sum(paid.values()) == 108
