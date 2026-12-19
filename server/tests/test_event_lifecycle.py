"""Account deletion, enrollment and voting must agree across competing requests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event as Signal

import pytest

from app.deps import DB, get_current_user
from app.main import app
from app.models import Enrollment, Event, Season, SeasonReservation, ServiceBooking, Submission, User
from app.rules import china_day
from app.services import likes, submissions
from app.services.users import delete_account
from tests.conftest import ADMIN, GOOD_LINK, TEST_DATABASE_URL, approve, login, submit

API = "/api/v1"
PROGRAMME = API + "/admin/programme"


def _delete_after_authentication(monkeypatch, session_factory, uid):
    def stale_user(db: DB):
        user = db.get(User, uid)
        with session_factory() as other:
            delete_account(other, uid)
        return user

    monkeypatch.setitem(app.dependency_overrides, get_current_user, stale_user)


@pytest.mark.parametrize("booking", ["retreat", "season"])
def test_deleted_account_cannot_recreate_booking(client, db, session_factory, monkeypatch, booking):
    h = login(client)
    other = login(client, "other")
    uid = client.get(API + "/me", headers=h).json()["id"]
    if booking == "retreat":
        data = dict(kind="retreat", title="团期", content={"capacity": 2})
        key = client.post(API + "/admin/services", headers=ADMIN, json=data).json()["id"]
        url = f"{API}/services/{key}/booking"
    else:
        period = db.get(Event, 1).season
        period.starts_on = china_day() + timedelta(days=1)
        db.commit()
        key = period.id
        url = f"{API}/seasons/{key}/reservation"
    with monkeypatch.context() as patch:
        _delete_after_authentication(patch, session_factory, uid)
        assert client.put(url, headers=h, json={"party_size": 2}).status_code == 400
    db.expire_all()
    assert db.get(User, uid).deleted_at
    assert not db.query(ServiceBooking).filter_by(user_id=uid).count()
    assert not db.query(SeasonReservation).filter_by(user_id=uid).count()
    # Old deployments could already have left a row after deletion.
    if booking == "retreat":
        db.add(ServiceBooking(item_id=key, user_id=uid, party_size=2))
        db.commit()
        assert client.get(f"{API}/services/{key}").json()["remaining"] == 2
        services = client.get(API + "/admin/services", headers=ADMIN).json()
        assert next(s for s in services if s["id"] == key)["booked"] == 0
        assert client.get(f"{API}/admin/services/{key}/bookings", headers=ADMIN).json() == []
    else:
        db.add(SeasonReservation(user_id=uid, season_id=key))
        db.commit()
        assert client.get(f"{PROGRAMME}/seasons/{key}/reservations", headers=ADMIN).json() == []
    assert client.put(url, headers=other, json={"party_size": 2}).is_success


@pytest.mark.parametrize("action", ["submit", "enroll"])
def test_deletion_between_authentication_and_enrollment(client, db, session_factory, monkeypatch, action):
    h = login(client)
    uid = client.get(API + "/me", headers=h).json()["id"]
    count = db.get(Event, 1).participant_count
    with monkeypatch.context() as patch:
        _delete_after_authentication(patch, session_factory, uid)
        if action == "submit":
            result = submit(client, h, url=GOOD_LINK)
        else:
            result = client.post(API + "/events/1/enroll", headers=h)
        assert result.status_code == 400
    db.expire_all()
    assert db.get(User, uid).deleted_at
    assert db.get(Event, 1).participant_count == count
    assert not db.query(Submission).filter_by(user_id=uid).count()
    assert not db.query(Enrollment).filter_by(user_id=uid).count()
    assert submit(client, login(client), url=GOOD_LINK).is_success


@pytest.mark.skipif(TEST_DATABASE_URL.startswith("sqlite"), reason="requires PostgreSQL row locks")
def test_first_submission_and_like_can_both_commit(client, db, monkeypatch):
    author, fan = login(client), login(client, "fan")
    wid = submit(client, author).json()["id"]
    approve(client, wid)
    entering, counted = Signal(), Signal()
    enroll, lock_users = submissions.enroll, likes.lock_users

    def before_enroll(*args):
        entering.set()
        assert counted.wait(10)
        return enroll(*args)

    def after_event_update(*args):
        counted.set()
        return lock_users(*args)

    monkeypatch.setattr(submissions, "enroll", before_enroll)
    monkeypatch.setattr(likes, "lock_users", after_event_update)
    body = dict(title="舞蹈", event_id=1, submit_mode="platform_find", finder_nickname="团长")
    with ThreadPoolExecutor(max_workers=2) as pool:
        entry = pool.submit(client.post, API + "/submissions", headers=fan, json=body)
        assert entering.wait(10)
        like = pool.submit(client.post, f"{API}/submissions/{wid}/like", headers=fan)
        assert entry.result(timeout=15).is_success
        assert like.result(timeout=15).is_success
    assert db.get(Submission, wid).like_count == 1
    assert db.query(Enrollment).filter_by(event_id=1).count() == 2


def _period(client, db):
    sid = db.get(Event, 1).season_id
    periods = client.get(PROGRAMME, headers=ADMIN).json()["seasons"]
    return f"{PROGRAMME}/seasons/{sid}", next(p for p in periods if p["id"] == sid)


@pytest.mark.parametrize("inherited", ["registration", "voting"])
def test_period_change_validates_inherited_deadlines(client, db, inherited):
    url, period = _period(client, db)
    day = china_day() + timedelta(days=1 if inherited == "voting" else 4)
    field = "registration_ends_at" if inherited == "voting" else "voting_ends_at"
    data = {"title": db.get(Event, 1).title, field: day.isoformat() + "T15:00:00+08:00"}
    assert client.put(PROGRAMME + "/events/1", headers=ADMIN, json=data).is_success
    end = day - timedelta(days=1) if inherited == "voting" else day
    result = client.put(url, headers=ADMIN, json={**period, "ends_on": end.isoformat()})
    assert result.status_code == 400 and "报名截止" in result.json()["detail"]
    db.expire_all()
    assert db.get(Season, period["id"]).ends_on.isoformat() == period["ends_on"]
    assert client.put(PROGRAMME + "/events/1", headers=ADMIN, json=data).is_success


def test_closed_voting_caps_registration_with_no_explicit_deadline(client):
    stop = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    data = {"title": "常规测试", "registration_ends_at": None, "voting_ends_at": stop}
    regular = client.post(PROGRAMME + "/regular", headers=ADMIN, json=data).json()["id"]
    patch = client.patch(API + "/admin/events/1", headers=ADMIN, json={"voting_ends_at": stop})
    assert patch.is_success
    edit = {**data, "title": "提前结束点赞的主题赛"}
    assert client.put(PROGRAMME + "/events/1", headers=ADMIN, json=edit).is_success
    h = login(client)
    calendar = client.get(API + "/seasons").json()
    cards = calendar["regular_events"] + [e for p in calendar["seasons"] for e in p["entries"]]
    for eid in (regular, 1):
        assert not next(e for e in cards if e["id"] == eid)["registration_open"]
        assert submit(client, h, event_id=eid).status_code == 400
    assert client.patch(API + "/admin/events/1", headers=ADMIN, json={"voting_ends_at": None}).is_success
    assert client.put(PROGRAMME + "/events/1", headers=ADMIN, json=edit).status_code == 400
    assert submit(client, h).is_success


def test_delayed_season_disables_votes_until_reopening(client, db):
    url, period = _period(client, db)
    wid = submit(client, login(client)).json()["id"]
    approve(client, wid)
    fan = login(client, "fan")
    path = f"{API}/submissions/{wid}"
    future = {**period, "starts_on": (china_day() + timedelta(days=1)).isoformat()}
    assert client.put(url, headers=ADMIN, json=future).is_success
    detail = client.get(path).json()
    assert not detail["voting_enabled"] and detail["voting_disabled_reason"] == "赛期尚未开始"
    assert client.post(path + "/like", headers=fan).status_code == 400
    assert client.get(path).json()["like_count"] == 0
    assert client.put(url, headers=ADMIN, json=period).is_success
    assert client.post(path + "/like", headers=fan).json()["like_count"] == 1


def test_frozen_author_and_repeat_like_after_re_registration(client):
    author, fan = login(client), login(client, "fan")
    uid = client.get(API + "/me", headers=author).json()["id"]
    wid = submit(client, author).json()["id"]
    approve(client, wid)
    path = f"{API}/submissions/{wid}"
    freeze = f"{API}/admin/users/{uid}/freeze"
    assert client.post(freeze, headers=ADMIN, json={"frozen": True}).is_success
    detail = client.get(path, headers=fan).json()
    assert not detail["voting_enabled"] and detail["voting_disabled_reason"] == "该作品暂不能点赞"
    assert client.post(path + "/like", headers=fan).status_code == 400
    assert client.post(freeze, headers=ADMIN, json={"frozen": False}).is_success
    assert client.get(path).json()["voting_enabled"]
    assert client.post(path + "/like", headers=fan).is_success
    assert client.delete(API + "/me", headers=fan).is_success
    fresh = login(client, "fan")
    assert client.get(path, headers=fresh).json()["liked"]
    rows = client.get(API + "/events/1/submissions", headers=fresh).json()["items"]
    assert next(row for row in rows if row["id"] == wid)["liked"]
    assert client.post(path + "/like", headers=fresh).json()["already_liked"]
    assert client.get(path, headers=fresh).json()["like_count"] == 1
    assert not client.get(path, headers=login(client, "other")).json()["liked"]
