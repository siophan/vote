"""Booking rules: departure closes sign-up, admin can cancel legacy trips, attribution is extended once."""
from datetime import UTC, datetime, timedelta

from app.models import Promoter, UserAttribution
from tests.conftest import ADMIN, client, db, login, session_factory  # noqa: F401

API = "/api/v1"


def _item(client, kind, **content):
    data = dict(kind=kind, title="测试服务", content={"location": "杭州", **content})
    if kind == "live":
        data["content"]["state"] = "upcoming"
    response = client.post(API + "/admin/services", json=data, headers=ADMIN)
    assert response.is_success, response.text
    return response.json()["id"]


def _aware(value):
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def test_departed_group_closes_booking(client):
    now = datetime.now(UTC)
    window = dict(starts_at=(now - timedelta(days=1)).isoformat(), ends_at=(now + timedelta(days=2)).isoformat())
    user = login(client)
    for kind in ("retreat", "trip"):
        key = _item(client, kind, capacity=10, **window)
        assert client.get(f"{API}/services/{key}").json()["state"] == "ended"
        assert client.put(f"{API}/services/{key}/booking", headers=user, json={"party_size": 2}).status_code == 400
    upcoming = _item(client, "retreat", starts_at=(now + timedelta(days=1)).isoformat())
    assert client.get(f"{API}/services/{upcoming}").json()["state"] == "open"
    assert client.put(f"{API}/services/{upcoming}/booking", headers=user, json={"party_size": 2}).is_success


def test_admin_cancels_legacy_trip_booking(client):
    trip = _item(client, "trip", capacity=2)
    guest = login(client, "trip_guest")
    assert client.put(f"{API}/services/{trip}/booking", headers=guest, json={"party_size": 2}).is_success
    roster = client.get(API + "/admin/services/retreat-bookings", headers=ADMIN).json()
    uid = next(b["user_id"] for b in roster if b["item_id"] == trip)
    assert client.delete(f"{API}/admin/services/{trip}/bookings/{uid}", headers=ADMIN).is_success
    assert client.get(f"{API}/services/{trip}").json()["remaining"] == 2
    assert client.delete(f"{API}/admin/services/{trip}/bookings/{uid}", headers=ADMIN).status_code == 404
    assert not [b for b in client.get(API + "/admin/services/retreat-bookings", headers=ADMIN).json()
                if b["item_id"] == trip]
    assert client.get(f"{API}/admin/services/{trip}/bookings", headers=ADMIN).json() == []
    assert client.get(f"{API}/services/{trip}", headers=guest).json()["party_size"] == 0
    other = _item(client, "academy")
    assert client.delete(f"{API}/admin/services/{other}/bookings/{uid}", headers=ADMIN).status_code == 404


def _attributed(client, db, name):
    headers = login(client, name)
    uid = client.get(f"{API}/me", headers=headers).json()["id"]
    now = datetime.now(UTC)
    promoter = Promoter(name="主理人", type="OPC_MANAGER", invite_code="P" + name, status="ACTIVE")
    db.add(promoter)
    db.flush()
    db.add(UserAttribution(user_id=uid, owner_promoter_id=promoter.id, first_order_at=now - timedelta(days=360),
                           valid_until=now + timedelta(days=5), last_activity_at=now - timedelta(days=360)))
    db.commit()
    return headers, uid


def _reset(db, uid):
    attr = db.get(UserAttribution, uid)
    attr.valid_until = datetime.now(UTC) + timedelta(days=5)
    db.commit()


def _extended(db, uid):
    db.expire_all()
    return _aware(db.get(UserAttribution, uid).valid_until) > datetime.now(UTC) + timedelta(days=300)


def test_booking_extends_attribution_once_per_item(client, db):
    headers, uid = _attributed(client, db, "attributed")
    key = _item(client, "retreat", capacity=10)
    book = f"{API}/services/{key}/booking"
    assert client.put(book, headers=headers, json={"party_size": 1}).is_success
    assert _extended(db, uid)  # a first, real booking is a service record

    _reset(db, uid)
    assert client.put(book, headers=headers, json={"party_size": 3}).is_success
    assert not _extended(db, uid)  # editing the party size is not a new service record

    assert client.delete(book, headers=headers).is_success
    assert client.get(f"{API}/services/{key}").json()["remaining"] == 10
    assert client.put(book, headers=headers, json={"party_size": 1}).is_success
    assert not _extended(db, uid)  # cancel-then-rebook cannot renew the attribution
    assert client.get(f"{API}/services/{key}", headers=headers).json()["party_size"] == 1
    assert client.get(f"{API}/services/{key}").json()["remaining"] == 9
    assert len(client.get(f"{API}/admin/services/{key}/bookings", headers=ADMIN).json()) == 1


def test_free_reminders_do_not_extend_attribution(client, db):
    headers, uid = _attributed(client, db, "viewer")
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    for kind in ("live", "academy"):
        key = _item(client, kind, starts_at=future)
        response = client.put(f"{API}/services/{key}/booking", headers=headers, json={"party_size": 1})
        assert response.is_success, response.text
        assert not _extended(db, uid)
    course = _item(client, "course", starts_at=future)
    assert client.put(f"{API}/services/{course}/booking", headers=headers, json={"party_size": 1}).is_success
    assert _extended(db, uid)
