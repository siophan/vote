from copy import deepcopy

from tests.conftest import ADMIN, approve, balance, fund, login, submit
from tests.test_shop import ADDRESS

ROOT="/api/v1"


def test_home_add_reorder_remove_banner(client):
    path = ROOT + "/admin/content/brand"
    original = client.get(path, headers=ADMIN).json()
    draft = deepcopy(original)
    banners = draft["content"]["banners"]
    extra = dict(banners[0], id="custom-yangge", name="秧歌迎新年", image="yangge.webp",
                 primary_target="event_submit:154", secondary_target="event_detail:154")
    for invalid in (dict(extra, image=""), dict(extra, id=banners[0]["id"]),
                    dict(extra, primary_target="event_submit:0")):
        banners.append(invalid)
        assert client.put(path, headers=ADMIN, json=draft).status_code == 400
        banners.pop()
    banners.append(extra)
    assert client.put(path, headers=ADMIN, json=draft).is_success
    saved = client.get(path, headers=ADMIN).json()
    assert saved["content"]["banners"] == banners
    public = client.get(ROOT + "/content/brand").json()["content"]["banners"]
    assert public[-1]["image"].endswith("/yangge.webp")
    assert public[-1]["primary_target"] == "submit"
    assert public[-1]["secondary_target"] == "events"
    direct = client.get(ROOT + "/content/brand?event_links=true").json()["content"]["banners"]
    assert direct[-1]["primary_target"] == "event_submit:154"
    assert direct[-1]["secondary_target"] == "event_detail:154"
    ordered = saved["content"]["banners"]
    ordered.insert(0, ordered.pop())
    reordered = client.put(path, headers=ADMIN, json=saved).json()
    assert client.get(ROOT + "/content/brand").json()["content"]["banners"][0]["id"] == extra["id"]
    reordered["content"]["banners"].pop(0)
    assert client.put(path, headers=ADMIN, json=reordered).json()["content"] == original["content"]
    assert client.get(path + "/versions", headers=ADMIN).json()[-1] == original


def test_publish_defaults_revision_and_permissions(client):
    staff=client.post(ROOT+"/admin/accounts",headers=ADMIN,json={
        "username":"support-staff","password":"support-fixture-pass","role":"support"}).json()
    assert staff["tabs"] == ["support","help"]
    token=client.post(ROOT+"/admin/auth/login",json={"username":"support-staff","password":"support-fixture-pass"}).json()["token"]
    scoped={"Authorization":"Bearer "+token}
    for key in ["brand","faq","user","privacy"]:
        path=ROOT+"/content/"+key
        update=ROOT+"/admin/content/"+key
        original=client.get(path).json()
        row=deepcopy(original)
        if key=="faq":
            row["content"]["items"][0]["a"]="可从首页打开赛事报名。"
        if key=="brand":
            row["content"]["banners"].reverse()
            row["content"]["banners"][0]["primary_target"]="support"
        allowed=key in {"faq","user","privacy"}
        assert client.put(update,headers=scoped,json=row).status_code == (200 if allowed else 403)
        if not allowed:
            assert client.put(update,headers=ADMIN,json=row).is_success
        assert client.put(update,headers=ADMIN,json=original).status_code==400
        assert client.get(path).json()["revision"]==1
        assert client.get(update+"/versions",headers=ADMIN).json()==[original]
    assert client.get(ROOT+"/admin/audit",headers=scoped).status_code==403
    logs=client.get(ROOT+"/admin/audit",headers=ADMIN).json()
    content=[x["resource"] for x in logs if x["resource"].startswith("content/")]
    assert len([r for r in content if "[" not in r])==4  # the four saves that went through
    # refused (403) and stale (400) attempts are kept too, marked with their status
    assert sorted(r for r in content if "[" in r)==sorted(
        ["content/brand [403]"]+[f"content/{k} [400]" for k in ["brand","faq","user","privacy"]])
    assert all("password" not in str(x) and token not in str(x) for x in logs)
    support=client.get(ROOT+"/support").json()
    support.update(email="care@example.org",response="通常 3 分钟回复")
    assert client.put(ROOT+"/admin/support",headers=scoped,json=support).is_success
    assert client.get(ROOT+"/support").json()==support
    assert client.get(ROOT+"/admin/accounts",headers=scoped).status_code==403
    assert client.patch(ROOT+"/admin/accounts/"+str(staff["id"]),headers=ADMIN,json={"role":"service"}).is_success
    assert client.get(ROOT+"/admin/me",headers=scoped).status_code==401


def test_work_to_redemption_and_member_progress(client):
    author=login(client,"ops-work-author")
    fan=login(client,"ops-work-fan")
    uid=client.get(ROOT+"/me",headers=author).json()["id"]
    assert client.patch(ROOT+"/me",headers=author,json={"city":"杭州市"}).is_success
    work=submit(client,author).json()["id"]
    approve(client,work)
    assert client.post(f"{ROOT}/submissions/{work}/referral?sender_id={uid}",headers=fan).is_success
    liked=client.post(f"{ROOT}/submissions/{work}/like",headers=fan)
    assert liked.is_success,liked.text
    ranks=client.get(ROOT+"/admin/rankings?city=杭州市",headers=ADMIN).json()["items"]
    assert ranks[0]["id"]==work and ranks[0]["visits"]==ranks[0]["like_count"]==1
    progress=client.get(f"{ROOT}/admin/users/{uid}/progress",headers=ADMIN).json()
    assert progress["today"]["uploads_rewarded"]>=1
    product=client.post(ROOT+"/admin/products",headers=ADMIN,json={
        "name":"兑换测试 单件","storefront":True,"price":100,"stock":1}).json()
    pid=product["id"]
    fund(client,author,150)
    initial=balance(client,author)
    assert client.put(f"{ROOT}/shop/redemptions/{pid}",headers=author).is_success
    assert client.get(ROOT+"/admin/selections",headers=ADMIN).json()["items"][0]["user_id"]==uid
    assert balance(client,author)==initial
    order=client.post(ROOT+"/orders",headers=author,json={"product_id":pid,"expected_price":100,
            "from_selection":True,"address":ADDRESS}).json()
    assert not client.get(ROOT+"/admin/selections",headers=ADMIN).json()["items"]
    assert balance(client,author)==initial-100
    assert client.post(f"{ROOT}/orders/{order['id']}/cancel",headers=author).is_success
    assert balance(client,author)==initial
    assert next(p for p in client.get(ROOT+"/products?storefront=true").json() if p["id"]==pid)["stock"]==1


def test_member_levels_profile_and_ledger_source(client):
    member=login(client,"levels-member")
    profile=client.get(ROOT+"/me",headers=member).json()
    uid=profile["id"]
    payload={"revision":0,"content":{"items":[{"threshold":0,"name":"银龄伙伴"},{"threshold":600,"name":"社区达人"}]}}
    assert client.put(ROOT+"/admin/content/levels",headers=ADMIN,json=payload).is_success
    assert client.get(ROOT+"/me",headers=member).json()["level_name"]=="银龄伙伴"
    assert client.get(ROOT+"/me/center",headers=member).json()["profile"]["next_level_value"]==600
    assert client.patch(f"{ROOT}/admin/users/{uid}/profile",headers=ADMIN,json={"city":"杭州市","community":"示例社区"}).is_success
    assert client.get(ROOT+"/me",headers=member).json()["city"]=="杭州"
    assert client.post(ROOT+"/me/checkin",headers=member).is_success
    entry=client.get(f"{ROOT}/admin/users/{uid}/ledger",headers=ADMIN).json()["items"][0]
    assert entry["rule_version_id"] and entry["balance_after"]==balance(client,member)


def test_trip_capacity_and_catalogue_options(client):
    root=ROOT+"/admin/services"
    config={"kind":"trip","title":"联调团期","content":{"capacity":3}}
    i=client.post(root,headers=ADMIN,json=config).json()["id"]
    route=f"{ROOT}/services/{i}/booking"
    first,second=login(client,"ops-trip-a"),login(client,"ops-trip-b")
    assert client.put(route,headers=first,json={"party_size":2}).is_success
    assert client.put(route,headers=second,json={"party_size":2}).status_code==400
    assert client.get(f"{ROOT}/services/{i}").json()["remaining"]==1
    assert client.delete(route,headers=first).is_success
    assert client.get(f"{ROOT}/services/{i}").json()["remaining"]==3
    assert client.get(ROOT+"/admin/service-options",headers=ADMIN).is_success
