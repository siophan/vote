from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import Event, Product, Submission
from app.service_demo import seed_service_demo
from tests.conftest import ADMIN, approve, login, submit

API = "/api/v1"


def test_v3_metadata_survives_old_editor_and_can_be_cleared(client):
    url = API + "/admin/services"
    fields = dict(video_url="https://video.example.org/course.mp4", duration="12:34",
                  instructor="王老师", instructor_badge="王", featured=True)
    data = dict(kind="academy", title="测试学堂", content=fields)
    key = client.post(url, json=data, headers=ADMIN).json()["id"]
    data["content"] = {"summary": "仅修改简介"}
    assert client.put(f"{url}/{key}", json=data, headers=ADMIN).is_success
    row = client.get(f"{API}/services/{key}").json()
    assert all(row[k] == v for k, v in fields.items())
    data["content"].update(video_url="", featured=False)
    assert client.put(f"{url}/{key}", json=data, headers=ADMIN).is_success
    row = client.get(f"{API}/services/{key}").json()
    assert not row["video_url"] and not row["featured"]


def test_retreat_capacity_and_cancellation(client):
    user, other = login(client), login(client, "retreat_guest")
    data = dict(kind="retreat", title="测试基地", content={"location": "杭州", "capacity": 3})
    url = API + "/admin/services"
    key = client.post(url, json=data, headers=ADMIN).json()["id"]
    detail = f"{API}/services/{key}"
    book = detail + "/booking"
    assert client.put(book, headers=user, json={"party_size": 2}).is_success
    assert client.get(detail).json()["remaining"] == 1
    assert client.put(book, headers=other, json={"party_size": 2}).status_code == 400
    data["content"]["capacity"] = 1
    assert client.put(f"{url}/{key}", json=data, headers=ADMIN).status_code == 400
    assert client.put(book, headers=user, json={"party_size": 3}).is_success
    assert client.get(detail).json()["remaining"] == 0
    assert client.delete(book, headers=user).is_success
    assert client.get(detail).json()["remaining"] == 3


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


def test_service_menu_permissions_and_retreat_roster(client):
    user = login(client)
    path = API + "/admin/services"
    def staff(role):
        credentials = dict(username="desk-"+role, password="service-test-123")
        res = client.post(API+"/admin/accounts", headers=ADMIN, json=dict(**credentials, role=role)).json()
        token = client.post(API+"/admin/auth/login", json=credentials).json()["token"]
        return res["tabs"], {"Authorization": "Bearer "+token}

    tabs, operator = staff("service")
    assert tabs == ["services", "diet", "retreat", "bookings"]
    tabs, editor = staff("editor")
    assert "content" in tabs and not set(tabs).intersection({"services","diet","retreat","bookings"})
    assert client.get(path+"/retreat-bookings", headers=editor).status_code == 403
    assert client.get(API+"/admin/content/brand", headers=operator).status_code == 403
    for kind in ("academy", "diet", "retreat"):
        item = {"kind":kind, "title":kind, "content":{"capacity":5} if kind=="retreat" else {}}
        key = client.post(path, json=item, headers=operator).json()["id"]
        assert [r["id"] for r in client.get(path+"?kind="+kind, headers=operator).json()] == [key]
        toggle = f"{path}/{key}/publication"
        assert client.patch(toggle, json={"active":False}, headers=operator).is_success
        assert not client.get(API+"/services/v3").json()[kind]
        assert client.patch(toggle, json={"active":True}, headers=operator).is_success
        assert client.get(API+"/services/v3").json()[kind][0]["id"] == key
    detail = f"{API}/services/{key}"
    assert client.put(detail+"/booking", headers=user, json={"party_size":3}).is_success
    assert client.get(path+"?kind=retreat", headers=operator).json()[0]["booked"] == 3
    row, = client.get(path+"/retreat-bookings", headers=operator).json()
    assert row["party_size"] == 3 and row["item_id"] == key
    url = f"{path}/{key}/bookings/{row['user_id']}"
    assert client.delete(url, headers=editor).status_code == 403
    assert client.delete(url, headers=operator).is_success
    assert client.get(detail).json()["remaining"] == 5
    assert client.delete(url, headers=operator).status_code == 404
    assert not client.get(path+"/retreat-bookings", headers=operator).json()
    assert client.post(path, headers=operator, json={"kind":"diet","title":"演示",
        "content":{"video_url":"http://video.example.org/sample.mp4"}}).status_code == 400
