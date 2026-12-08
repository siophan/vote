from datetime import timedelta

from app.rules import china_day
from tests.conftest import ADMIN, approve, login, submit

API = "/api/v1"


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
