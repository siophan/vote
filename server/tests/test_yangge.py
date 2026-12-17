from datetime import timedelta

from app.models import AdminAccount, FlowerLedger, User, YanggeAward, YanggeWork
from app.rules import china_day
from tests.conftest import ADMIN, GOOD_LINK, login

BASE = "/api/v1/yangge"
OPS = "/api/v1/admin/yangge"
ENTRY = dict(period=1, event="dance", video_url=GOOD_LINK)
APPROVE = dict(status="approved", title="冬日秧歌", feed_token="sample")


def setup(client, days=0):
    cfg = client.get(OPS, headers=ADMIN).json()["config"]
    for i, p in enumerate(cfg["periods"]):
        day = china_day() + timedelta(days=i * 15 + days)
        p.update(start=str(day), end=str(day + timedelta(days=14)))
    saved = client.put(OPS + "/settings", headers=ADMIN, json=cfg)
    assert saved.status_code == 200, saved.text
    return saved.json()


def test_isolated_vote_and_award(client, db, monkeypatch):
    author, voter = login(client), login(client, "user_b")
    old = client.get("/api/v1/rankings").json()
    cfg = setup(client)
    assert client.get(BASE).json()["periods"][0]["state"] == "live"
    assert client.post(BASE+"/works", json=ENTRY).status_code == 401
    assert client.post(BASE+"/works", json=dict(ENTRY, period=2), headers=author).status_code == 404
    assert client.post(BASE+"/works", json=dict(ENTRY, period=2, event="health"), headers=author).status_code == 400
    assert client.post(BASE+"/works", json=dict(ENTRY, video_url="https://example.org/a"), headers=author).status_code == 400
    wid = client.post(BASE+"/works", json=ENTRY, headers=author).json()["id"]
    assert client.post(BASE+"/works", json=ENTRY, headers=voter).status_code == 400
    assert client.get(BASE+"/works").json()["items"] == []
    assert not client.get(BASE+"/mine", headers=voter).json()["items"]
    assert client.get(BASE+"/mine", headers=author).json()["items"][0]["status"] == "pending"
    path = f"{OPS}/works/{wid}"
    vote = f"{BASE}/works/{wid}/vote"
    assert client.post(vote, headers=voter).status_code == 400
    assert client.post(path+"/review", headers=ADMIN, json=APPROVE).status_code == 200
    assert client.post(vote, headers=author).status_code == 400
    for first in [True, False]:
        assert client.post(vote, headers=voter).json()["added"] is first
    for suffix in ["", "?period=1", "?period=1&event=dance"]:
        item = client.get(BASE+"/works"+suffix, headers=voter).json()["items"][0]
        assert item["score"] == 1 and item["liked"] and item["feed_token"] == "token/sample"
    assert not client.get(BASE+"/works?period=2").json()["items"]
    assert client.get("/api/v1/rankings").json() == old
    cfg["periods"][0]["events"][0]["enabled"] = False
    cfg = client.put(OPS+"/settings", headers=ADMIN, json=cfg).json()
    assert not client.get(BASE+"/works").json()["items"]
    assert not client.get(OPS+"/works?board=true", headers=ADMIN).json()["items"]
    assert client.get(OPS+"/works?status=approved", headers=ADMIN).json()["items"]
    cfg["periods"][0]["events"][0]["enabled"] = True
    cfg = client.put(OPS+"/settings", headers=ADMIN, json=cfg).json()
    prize = dict(kind="stage", flowers=8, title="优秀奖")
    assert client.post(path+"/award", headers=ADMIN, json=prize).status_code == 400
    monkeypatch.setattr("app.routers.yangge.china_day", lambda: china_day()+timedelta(days=15))
    assert client.post(path+"/award", headers=ADMIN, json=prize).status_code == 200
    assert client.post(path+"/award", headers=ADMIN, json=prize).status_code == 400
    prize.update(kind="final")
    assert client.post(path+"/award", headers=ADMIN, json=prize).status_code == 400
    monkeypatch.setattr("app.routers.yangge.china_day", lambda: china_day()+timedelta(days=60))
    assert client.post(path+"/award", headers=ADMIN, json=prize).status_code == 200
    assert db.query(YanggeAward).count() == 2
    assert sum(x.delta for x in db.query(FlowerLedger).filter_by(reason="yangge_award")) == 16
    assert db.get(User, db.get(YanggeWork, wid).user_id).flower_balance == 16
    assert client.post(path+"/review", headers=ADMIN, json={"status":"rejected","reason":"撤回"}).status_code == 400
    cfg["periods"][0]["events"].pop(0)
    assert client.put(OPS+"/settings", headers=ADMIN, json=cfg).status_code == 400


def test_config_reserve_and_roles(client, db):
    user = login(client)
    cfg = setup(client, 2)
    assert client.get(BASE).json()["periods"][0]["future"]
    assert client.post(BASE+"/works", json=ENTRY, headers=user).status_code == 400
    for _ in range(2):
        assert client.put(BASE+"/reservations/1", headers=user).json()["saved"]
    assert client.get(BASE, headers=user).json()["periods"][0]["saved"]
    assert len(client.get(OPS+"/reservations?period=1", headers=ADMIN).json()["items"]) == 1
    assert client.delete(BASE+"/reservations/1", headers=user).json()["saved"] is False
    cfg["periods"][1]["name"] = "第二期"
    cfg["periods"][0]["events"][0]["enabled"] = False
    assert client.put(OPS+"/settings", headers=ADMIN, json=cfg).status_code == 200
    assert client.put(OPS+"/settings", headers=ADMIN, json=cfg).status_code == 400
    current = client.get(BASE).json()
    assert current["periods"][1]["name"] == "第二期"
    assert len(current["periods"][0]["events"]) == 1
    cfg["revision"] += 1
    cfg["published"] = False
    assert client.put(OPS+"/settings", headers=ADMIN, json=cfg).status_code == 200
    assert client.get(BASE).status_code == 404
    admin = db.get(AdminAccount, 1)
    admin.role = "reviewer"
    db.commit()
    assert client.put(OPS+"/settings", headers=ADMIN, json=cfg).status_code == 403
    assert client.post(OPS+"/works/1/award", headers=ADMIN, json=dict(kind="stage", title="奖", flowers=1)).status_code == 403
    admin.role = "editor"
    db.commit()
    assert client.post(OPS+"/works/1/review", headers=ADMIN, json=APPROVE).status_code == 403
    admin.role = "support"
    db.commit()
    assert client.get(OPS, headers=ADMIN).status_code == 403


def test_rejection(client):
    author = login(client)
    setup(client)
    wid = client.post(BASE+"/works", json=ENTRY, headers=author).json()["id"]
    path = f"{OPS}/works/{wid}/review"
    assert client.post(path, headers=ADMIN, json=dict(status="approved")).status_code == 400
    assert client.post(path, headers=ADMIN, json=dict(status="rejected")).status_code == 400
    assert client.post(path, headers=ADMIN, json=dict(status="rejected", reason="不清晰")).status_code == 200
    assert client.get(BASE+"/mine", headers=author).json()["items"][0]["reason"] == "不清晰"
    assert client.post(BASE+"/works", json=ENTRY, headers=author).status_code == 200


def test_campaign_banner_legacy_and_visibility(client):
    path = "/api/v1/admin/content/brand"
    draft = client.get(path, headers=ADMIN).json()
    slides = draft["content"]["banners"]
    slides.append(dict(slides[0], id="custom-yangge", name="秧歌迎新年", image="yangge.webp",
                       primary_target="event_submit:154", secondary_target="event_detail:154"))
    assert client.put(path, headers=ADMIN, json=draft).is_success
    url = "/api/v1/content/brand?event_links=true"
    assert client.get(url).json()["content"]["banners"][-1]["primary_target"] == "event_submit:154"
    url += "&yangge_links=true"
    banner = client.get(url).json()["content"]["banners"][-1]
    assert (banner["primary_target"], banner["secondary_target"]) == ("yangge_signup", "yangge_center")
    cfg = client.get(OPS, headers=ADMIN).json()["config"]
    cfg["hide_legacy_banner"] = True
    assert client.put(OPS+"/settings", headers=ADMIN, json=cfg).is_success
    for legacy in ("/api/v1/content/brand", "/api/v1/content/brand?event_links=true"):
        assert len(client.get(legacy).json()["content"]["banners"]) == len(slides) - 1
    assert client.get(url).json()["content"]["banners"][-1]["primary_target"] == "yangge_signup"
    cfg = client.get(OPS, headers=ADMIN).json()["config"]
    cfg["published"] = False
    assert client.put(OPS+"/settings", headers=ADMIN, json=cfg).is_success
    assert len(client.get(url).json()["content"]["banners"]) == len(slides) - 1
