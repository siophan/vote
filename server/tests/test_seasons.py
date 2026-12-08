from datetime import date

from app.season_programme import seed_seasons
from tests.conftest import GOOD_LINK, approve, login, submit

BASE = "/api/v1"


def today(db, monkeypatch, day):
    from app.models import Season
    from app.season_programme import PROGRAMME
    for i, (_, start, end, _) in enumerate(PROGRAMME,1):
        s=db.get(Season,i)
        s.starts_on=date.fromisoformat(start)
        s.ends_on=date.fromisoformat(end)
    db.commit()
    for module in ("app.services.seasons", "app.routers.seasons"):
        monkeypatch.setattr(module + ".china_day", lambda: day)


def test_calendar_reservations_and_rollover(client, db, monkeypatch):
    seed_seasons(db)
    seed_seasons(db)
    today(db,monkeypatch, date(2026, 12, 8))
    calendar = client.get(BASE + "/seasons").json()
    assert len(calendar["seasons"]) == len(calendar["events"]) == 5
    assert calendar["current"]["status"] == "即将开始"
    assert calendar["events"][0]["title"] == "冬日全家福专场"
    event_id = calendar["events"][0]["id"]
    path = BASE + "/seasons/1/reservation"
    assert client.put(path).status_code == 401
    user = login(client)
    for _ in range(2):
        assert client.put(path, headers=user).json() == {"saved": True}
    assert client.get(BASE + "/seasons", headers=user).json()["current"]["saved"]
    assert not client.get(BASE + "/seasons").json()["current"]["saved"]
    assert client.delete(path, headers=user).json() == {"saved": False}
    assert not client.get(BASE + "/seasons", headers=user).json()["current"]["saved"]
    assert submit(client, user, event_id=event_id).status_code == 400
    today(db,monkeypatch, date(2026, 12, 15))
    assert client.put(path, headers=user).status_code == 400
    today(db,monkeypatch, date(2027, 1, 1))
    assert client.get(BASE + "/seasons").json()["current"]["title"] == "新年开运季"
    assert submit(client, user, event_id=event_id).status_code == 400


def test_season_competition_end_to_end(client, db, monkeypatch):
    seed_seasons(db)
    today(db,monkeypatch, date(2026, 12, 20))
    user, fan = login(client), login(client, "fan")
    events = client.get(BASE + "/seasons").json()["events"]
    event_id = events[0]["id"]
    programme = client.get(f"{BASE}/season-events/{event_id}").json()
    assert programme["groups"] == ["全国"]
    body = {"event_id": event_id, "title": "我的全家福", "video_url": GOOD_LINK + "family"}
    assert client.post(BASE + "/submissions", json={**body, "entry_group": "无效组"}, headers=user).status_code == 400
    work = client.post(BASE + "/submissions", json={**body, "entry_group": "全国"}, headers=user).json()
    assert work["entry_group"] == "全国"
    assert client.get(BASE + "/rankings?season_id=1").json() == []
    assert client.get(BASE + "/seasons").json()["participants"] == 1
    assert submit(client, user, event_id=events[1]["id"]).status_code == 200
    assert client.get(BASE + "/seasons").json()["participants"] == 1
    wid = work["id"]
    owner = work["author"]["id"]
    referral = f"{BASE}/submissions/{wid}/referral?sender_id={owner}"
    assert client.post(referral, headers=fan).status_code == 404
    approve(client, wid)
    for _ in range(2):
        assert client.post(referral, headers=fan).status_code == 200
    client.post(referral, headers=user)
    assert client.get(f"{BASE}/submissions/{wid}").json()["share_count"] == 1
    assert client.get(BASE + "/works/feed?season_id=1").json()[0]["shares"] == 1
    assert client.get(BASE + "/rankings?season_id=1").json()[0]["submission_id"] == wid
    assert client.get(BASE + "/rankings?season_id=2").json() == []
    assert client.get(BASE + "/works/feed?season_id=2").json() == []
