from sqlalchemy import select

from app.models import Submission, User
from tests.conftest import ADMIN, approve, login, submit

API = "/api/v1"


def test_member_dashboard_and_rank_scopes(client, db):
    a, b = login(client, "center_a"), login(client, "center_b")
    for h, city in [(a, "杭州"), (b, "上海")]:
        client.patch(API + "/me", headers=h, json={"city": city})
    top = submit(client, b, title="全国第一").json()["id"]
    own = submit(client, a, title="同城第一").json()["id"]
    submit(client, a, title="审核中")
    for work in (top, own):
        approve(client, work)
    db.get(Submission, top).like_count = 20
    db.get(Submission, own).like_count = 10
    db.commit()
    assert client.get(API + "/me/center").status_code == 401
    data = client.get(API + "/me/center", headers=a).json()
    assert (data["current_works"], data["previous_works"], data["awaiting_receipt"]) == (2, 0, 0)
    assert data["days"] == 1 and data["profile"]["received_like_count"] == 10
    ranks = API + "/center/rankings"
    assert client.get(ranks).json()["my_rank"] is None
    assert client.get(ranks + "?scope=city").status_code == 400
    first = client.get(ranks + "?limit=1", headers=a).json()
    assert first["my_rank"] == 2 and first["has_more"] and first["items"][0]["id"] == top
    assert client.get(ranks + "?offset=1", headers=a).json()["items"][0]["mine"]
    local = client.get(ranks + "?scope=city", headers=a).json()
    assert local["my_rank"] == 1 and len(local["items"]) == 1
    db.scalar(select(User).where(User.openid == "center_b")).frozen = True
    db.commit()
    assert client.get(ranks, headers=a).json()["my_rank"] == 1


def test_member_preferences_and_managed_contacts(client):
    a, b = login(client, "prefs_a"), login(client, "prefs_b")
    path = API + "/me/accessibility"
    prefs = {"large_text": True, "narration": True, "checkin_notice": False}
    assert client.put(path, json=prefs).status_code == 401
    assert client.put(path, json=prefs, headers=a).json() == prefs
    assert client.get(API + "/me/center", headers=a).json()["accessibility"] == prefs
    assert not client.get(path, headers=b).json()["large_text"]
    assert client.get(API + "/support").json()["wechat"] == ""
    conf = {"wechat": "test_account", "group_size": 342, "group_qr": "https://example.com/group.png"}
    admin = API + "/admin/support"
    assert client.put(admin, json=conf, headers=a).status_code in (401, 403)
    assert client.put(admin, json=conf, headers=ADMIN).is_success
    assert client.get(API + "/support").json()["group_size"] == 342
    assert not client.put(admin, json={"group_qr": "javascript:noop"}, headers=ADMIN).is_success
