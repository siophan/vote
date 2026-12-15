from io import BytesIO

from PIL import Image

from tests.conftest import ADMIN, login, submit, approve

API = "/api/v1"


def test_uploads_publish_to_their_configured_surfaces(client, tmp_path, monkeypatch):
    monkeypatch.setattr("app.routers.admin_shop.UPLOADS_DIR", tmp_path)
    monkeypatch.setattr("app.routers.programme.UPLOADS_DIR", tmp_path)
    buf = BytesIO()
    Image.new("RGB", (24, 24), "white").save(buf, "PNG")
    files = {"file": ("素材.png", buf.getvalue(), "image/png")}
    refs = {}
    for scope in ("content","support","events","submissions","services"):
        path = API + "/admin/media/" + scope
        assert client.post(path, files=files).status_code == 401
        assert client.post(path, headers=ADMIN, files={"file":("bad.png", b"bad")}).status_code == 400
        ref = client.post(path, headers=ADMIN, files=files).json()["image"]
        assert ref.startswith("upload:"+scope+"/")
        with Image.open(tmp_path / ref.removeprefix("upload:")) as image:
            assert image.size == (24,24) and image.format == "WEBP"
        refs[scope] = ref

    brand = client.get(API+"/admin/content/brand",headers=ADMIN).json()
    brand["content"]["logo"] = brand["content"]["banners"][0]["image"] = refs["content"]
    assert client.put(API+"/admin/content/brand",json=brand,headers=ADMIN).is_success
    published = client.get(API+"/content/brand").json()["content"]
    assert published["logo"] == published["banners"][0]["image"]
    assert published["logo"].endswith(refs["content"][7:])

    support_path = API+"/admin/support"
    assert client.put(support_path,headers=ADMIN,json={"email":" care@example.org "}).is_success
    qrs = {"contact_qr":refs["support"], "group_qr":refs["support"]}
    assert client.put(support_path,headers=ADMIN,json={**qrs,"email":"  "}).json()["email"] == "care@example.org"
    invalid = client.put(support_path,headers=ADMIN,json={"email":"invalid","contact_qr":""})
    assert invalid.status_code == 400 and "email" in invalid.json()["detail"]
    cfg = client.get(API+"/support").json()
    assert cfg["contact_qr"] == cfg["group_qr"] and cfg["contact_qr"].endswith(refs["support"][7:])
    entry = {"title":"新封面","cover":refs["events"],"entry_background":refs["events"]}
    assert client.put(API+"/admin/programme/events/1",headers=ADMIN,json=entry).is_success
    assert client.get(API+"/events/1").json()["cover_url"].endswith(refs["events"][7:])
    event_path = API + "/admin/programme/events/1"
    assert client.put(event_path, headers=ADMIN, json={"title":"改名"}).is_success
    assert client.get(API+"/season-events/1").json()["entry_background_url"].endswith(refs["events"][7:])
    assert client.put(event_path, headers=ADMIN, json={"title":"改名","entry_background":""}).is_success
    assert client.get(API+"/season-events/1").json()["entry_background_url"] is None
    assert client.get(API+"/events/1").json()["cover_url"].endswith(refs["events"][7:])
    work = submit(client,login(client)).json()["id"]
    approve(client, work, cover_url=refs["submissions"])
    assert client.get(API+f"/submissions/{work}").json()["cover_url"].endswith(refs["submissions"][7:])
    item = {"title":"测试课","kind":"course","content":{"image":refs["services"]}}
    sid = client.post(API+"/admin/services",headers=ADMIN,json=item).json()["id"]
    assert client.get(API+f"/services/{sid}").json()["image_url"].endswith(refs["services"][7:])

    monkeypatch.setattr("app.routers.programme.UPLOADS_DIR", tmp_path)
    image = client.post(API+"/admin/products/image",headers=ADMIN,files=files).json()["image"]
    product = client.post(API+"/admin/products",headers=ADMIN,json={
        "name":"首页主图测试","storefront":True,"price":50,"stock":1}).json()["id"]
    gifts = API+"/admin/programme/seasons/1/gifts"
    assert client.put(gifts,headers=ADMIN,json={"product_ids":[product],"product_images":{product:image}}).is_success
    gift = client.get(API+"/seasons").json()["home_gifts"][0]
    sku = next(p for p in client.get(API+"/products?storefront=true").json() if p["id"]==product)
    assert sku["image_url"] == gift["image_url"] and gift["image_url"].endswith(image[7:])
    assert client.put(gifts,headers=ADMIN,json={"product_ids":[],"product_images":{product:image}}).status_code == 400
    assert client.delete(API+"/admin/programme/events/1",headers=ADMIN).is_success
    saved_work = client.get(API+f"/submissions/{work}").json()
    assert saved_work["event_available"] is False and saved_work["voting_enabled"] is False

    from app.admin_roles import permitted
    assert permitted("support","media/{scope}",{"scope":"support"})
    assert not permitted("support","media/{scope}",{"scope":"events"})
