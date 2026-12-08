from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import Event, Product, Submission
from app.service_demo import seed_service_demo
from tests.conftest import ADMIN, approve, login, submit

API = "/api/v1"


def test_catalogue_and_private_bookings(client, db):
    seed_service_demo(db)
    seed_service_demo(db)
    items = client.get(API + "/services").json()
    assert len(items) == 10
    kit = next(x for x in items if x["kind"] == "kit")
    assert kit["price_cents"] == 2990 and kit["stock"] == 20
    db.get(Product, kit["product_id"]).active = False
    db.commit()
    assert client.get(f"{API}/services/{kit['id']}").status_code == 404
    base = API + "/admin/services"
    user, other = login(client), login(client, "other_guest")
    assert client.get(base, headers=user).status_code in (401, 403)
    for kind, state, count in [("trip", "open", 2), ("course", "open", 1), ("live", "upcoming", 1)]:
        future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
        data = {"kind": kind, "title": "报名测试", "content": {"starts_at": future, "state": state}}
        item = client.post(base, json=data, headers=ADMIN).json()["id"]
        url = f"{API}/services/{item}"
        book = url + "/booking"
        assert client.put(book, json={}).status_code == 401
        assert client.put(book, headers=user, json={"party_size": count}).is_success
        assert client.put(book, headers=user, json={"party_size": count}).is_success
        assert client.get(url, headers=user).json()["party_size"] == count
        assert client.get(url, headers=other).json()["party_size"] == 0
        assert len(client.get(f"{base}/{item}/bookings", headers=ADMIN).json()) == 1
        assert client.delete(book, headers=user).is_success
        data["content"]["state"] = "ended"
        assert client.put(f"{base}/{item}", headers=ADMIN, json=data).is_success
        assert client.put(book, headers=user, json={}).status_code == 400
        data["active"] = False
        client.put(f"{base}/{item}", headers=ADMIN, json=data)
        assert client.get(url).status_code == 404


def test_service_recipes_and_live_configuration(client, db):
    path = API + "/admin/services"
    bad_room = {"kind": "live", "title": "直播", "content": {"state": "live"}}
    assert client.post(path, headers=ADMIN, json=bad_room).status_code == 400
    bad_room["content"]["room_appid"] = "wx1234567890abcdef"
    room = client.post(path, headers=ADMIN, json=bad_room).json()["id"]
    assert client.get(f"{API}/services/{room}").json()["room_appid"] == "wx1234567890abcdef"
    event = db.scalar(select(Event.id).order_by(Event.id))
    work = submit(client, login(client), event_id=event, title="家常菜").json()
    data = {"kind": "recipe", "title": "收录菜谱", "submission_id": work["id"], "content": {"body": "步骤"}}
    assert client.post(path, headers=ADMIN, json=data).status_code == 400
    approve(client, work["id"])
    rid = client.post(path, headers=ADMIN, json=data).json()["id"]
    assert client.get(f"{API}/services/{rid}").json()["work_title"] == "家常菜"
    db.get(Submission, work["id"]).author.frozen = True
    db.commit()
    assert client.get(f"{API}/services/{rid}").status_code == 404
