from datetime import timedelta

from app.rules import china_day
from tests.conftest import ADMIN, approve, login, submit

API = "/api/v1"


def test_regular_lifecycle_and_entry_details(client):
    root = API + "/admin/programme"
    body = dict(title="常规声音赛", topic_tag="#声音", entry_groups=["独唱", "合唱"],
                honor="好声音", share_template="一起唱", category="声乐")
    event_id = client.post(root+"/regular", headers=ADMIN, json=body).json()["id"]
    info = f"{API}/season-events/{event_id}"
    assert client.get(info).json()["groups"] == body["entry_groups"]
    assert client.get(info).json()["honor"] == "好声音"
    state = f"{root}/regular/{event_id}/publication"
    assert client.put(state+"?published=false", headers=ADMIN).is_success
    assert client.get(info).status_code == 404
    events = client.get(root, headers=ADMIN).json()["events"]
    assert any(e["id"] == event_id and e["regular"] and not e["published"] for e in events)
    assert client.put(f"{root}/events/{event_id}", headers=ADMIN, json=dict(body,honor="")).is_success
    assert client.put(state+"?published=true", headers=ADMIN).is_success
    assert client.get(info).json()["honor"] is None
    rows = client.get(API+"/seasons").json()["regular_events"]
    assert next(e for e in rows if e["id"] == event_id)["share_template"] == "一起唱"


def test_theme_card_fields_survive_legacy_edit_and_can_be_cleared(client):
    root = API + "/admin/programme"
    season = client.get(root, headers=ADMIN).json()["seasons"][0]
    fields = dict(title="我家老宝贝的可爱日常", subtitle="欢乐生活家", category="家庭欢乐",
                  badge_image="theme-badge-fortune.png", ai_label="原声实拍优先", heat=94,
                  cover="event-cover-97.webp", desc="记录老人可爱幽默的瞬间。")
    created = client.post(f"{root}/seasons/{season['id']}/events", headers=ADMIN, json=fields)
    assert created.is_success
    eid = created.json()["id"]
    path = f"{root}/events/{eid}"
    assert client.put(path, headers=ADMIN, json={"title": fields["title"]}).is_success
    stored = next(e for e in client.get(root, headers=ADMIN).json()["events"] if e["id"] == eid)
    assert all(stored[k] == v for k, v in fields.items())
    public = next(e for e in client.get(API + "/seasons").json()["events"] if e["id"] == eid)
    assert public["badge_url"].endswith("/theme-badge-fortune.png")
    assert public["subtitle"] == fields["subtitle"] and public["category"] == fields["category"]
    assert client.put(path, headers=ADMIN, json={**fields, "badge_image": "", "category": ""}).is_success
    cleared = client.get(f"{API}/events/{eid}").json()
    assert cleared["badge_url"] is None and cleared["category"] == ""


def test_configurable_programme_and_sync_reward_and_cover(client):
    root=API+"/admin/programme"
    board=client.get(root,headers=ADMIN).json()
    assert len(board["seasons"])==len(board["events"])==5 and "categories" not in board
    for path in ("/events","/categories"):
        assert client.post(root+path,headers=ADMIN,json={}).status_code in (404,405)
    sid=board["seasons"][0]["id"]
    ids=[r["id"] for r in sorted(board["events"],key=lambda x:x["season_id"])]
    period=board["seasons"][0]
    product=client.post(API+"/admin/products",headers=ADMIN,json={"name":"运营测试奖品 单件","storefront":True,"price":460,"stock":2}).json()
    assert client.put(root+f"/events/{ids[0]}",headers=ADMIN,json={**board["events"][0],"reward_product_id":product["id"]}).is_success
    calendar = client.get(API + "/seasons").json()
    assert [e["id"] for e in calendar["events"]] == ids and calendar["rewards"][0]["price"] == 460
    assert client.patch(API + f"/admin/products/{product['id']}", headers=ADMIN, json={"price":350}).is_success
    assert client.get(API + f"/events/{ids[0]}").json()["reward_text"].endswith("350 朵")
    assert client.get(API + "/seasons").json()["rewards"][0]["price"] == 350
    author = login(client,"operations_author")
    work = submit(client,author,event_id=ids[0]).json()
    approve(client,work["id"],cover_url="category-family.webp")
    feed = client.get(API + f"/works/feed?season_id={sid}").json()
    assert feed[0]["cover_url"].endswith("category-family.webp")
    assert client.get(API + f"/center/rankings?season_id={sid}",headers=author).json()["my_rank"] == 1
    assert client.patch(API + f"/admin/products/{product['id']}", headers=ADMIN, json={"active":False}).is_success
    assert not client.get(API + "/seasons").json()["rewards"]
    assert client.put(root + f"/seasons/{sid}", json={**period,"publication":"archived"}, headers=ADMIN).is_success
    assert submit(client,author,event_id=ids[0]).status_code == 400

def test_season_and_entry_lifecycle(client, db):
    from app.season_programme import seed_seasons
    root = API + "/admin/programme"
    data = {"title":"新增赛期","starts_on":"2028-02-01","ends_on":"2028-02-15","sort_order":0}
    sid = client.post(root+"/seasons", headers=ADMIN, json=data).json()["id"]
    period = root+f"/seasons/{sid}"
    assert all(s["id"] != sid for s in client.get(API+"/seasons").json()["seasons"])
    renamed = {**data, "publication":"published", "title":"新赛期"}
    assert client.put(period,headers=ADMIN,json={**renamed, "cover":"category-family.webp"}).is_success
    assert client.put(period,headers=ADMIN,json=renamed).is_success
    assert client.get(API+"/seasons").json()["seasons"][0]["cover_url"].endswith("/category-family.webp")
    event = {"title":"跨年金曲","sort_order":9}
    eid = client.post(period+"/events",headers=ADMIN,json=event).json()["id"]
    assert client.post(period+"/events",headers=ADMIN,json=event).status_code == 400
    assert client.put(root+f"/events/{eid}",headers=ADMIN,json={**event,"title":"新子分类"}).is_success
    first = client.get(API+"/seasons").json()["seasons"][0]
    assert first["title"] == "新赛期" and [r["title"] for r in first["entries"]] == ["新子分类"]
    assert client.delete(root+f"/events/{eid}",headers=ADMIN).is_success
    assert client.get(API+f"/events/{eid}").status_code == 404
    assert client.put(period,headers=ADMIN,json={**renamed,"cover":""}).is_success
    assert client.get(API+"/seasons").json()["seasons"][0]["cover_url"] is None
    assert client.delete(period,headers=ADMIN).is_success
    assert client.delete(root+"/events/1",headers=ADMIN).is_success
    assert seed_seasons(db) == 0
    board = client.get(root,headers=ADMIN).json()
    assert len(board["seasons"]) == 5 and len(board["events"]) == 4
