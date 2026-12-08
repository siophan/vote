"""The 大秧歌 standing zone: open all year, outside the seasonal programme."""
from sqlalchemy import select

from app.models import Event, Season, ZoneEntry
from app.zones import YANGGE, seed_zones
from tests.conftest import ADMIN, approve, login, submit

BASE = "/api/v1"


def zone(client, headers=None):
    zones = client.get(BASE + "/zones", headers=headers or {}).json()["zones"]
    assert [z["name"] for z in zones] == [YANGGE]
    return zones[0]


def test_zone_lists_ten_events_apart_from_seasons(client):
    z = zone(client)
    assert z["count"] == 10 and z["cover_url"].endswith("yangge.webp")
    assert z["entries"][0]["title"] == "东北大秧歌，扭出好日子"
    assert z["entries"][0]["reward_text"] == "红绸太极扇 · 380 朵"
    zone_ids = {e["id"] for e in z["entries"]}
    calendar = client.get(BASE + "/seasons").json()
    assert not zone_ids & {e["id"] for s in calendar["seasons"] for e in s["entries"]}
    assert not zone_ids & {e["id"] for e in client.get(BASE + "/events").json()["items"]}
    detail = client.get(f"{BASE}/events/{z['entries'][0]['id']}").json()
    assert detail["title"] == "东北大秧歌，扭出好日子"
    programme = client.get(f"{BASE}/season-events/{z['entries'][0]['id']}").json()
    assert programme["season"] is None and programme["zone"] == YANGGE and programme["groups"] == ["城市→社区组"]


def test_zone_event_submit_approve_and_like_even_with_no_open_season(client, db):
    for period in db.scalars(select(Season)):
        period.publication = "archived"
    db.commit()
    author, fan = login(client, "yangge_author"), login(client, "yangge_fan")
    event_id = zone(client)["entries"][0]["id"]
    r = submit(client, author, event_id=event_id)
    assert r.status_code == 200, r.text
    work_id = r.json()["id"]
    approve(client, work_id)
    detail = client.get(f"{BASE}/submissions/{work_id}", headers=fan).json()
    assert detail["event_available"] and detail["voting_enabled"]
    liked = client.post(f"{BASE}/submissions/{work_id}/like", headers=fan)
    assert liked.status_code == 200, liked.text
    assert client.get(f"{BASE}/events/{event_id}/submissions").json()["total"] == 1


def test_admin_sees_zone_events(client):
    found = client.get(BASE + "/admin/events", params={"q": "秧歌"}, headers=ADMIN).json()
    assert found["total"] == 7  # zone titles containing 秧歌


def test_seed_zones_is_idempotent_and_keeps_counters(db):
    event = db.scalar(select(Event).where(Event.title == "陕北秧歌腰鼓队"))
    event.like_count = 5
    db.commit()
    assert seed_zones(db) == 0
    db.commit()
    assert db.scalar(select(Event.like_count).where(Event.id == event.id)) == 5
    assert len(db.scalars(select(ZoneEntry)).all()) == 10
