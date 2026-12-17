from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile

from tests.conftest import ADMIN, login, submit, approve, balance

A = "/api/v1/admin"
D = A + "/work-desk"
B = "/api/v1"


def action(client,w,cmd,rev=1,note=""):
    return client.post(A+"/works/batch",headers=ADMIN,json={
        "items":[dict(id=w,revision=rev)], "action":cmd,"note":note})


def info(client,w):
    response = client.get(D+f"/{w}",headers=ADMIN)
    assert response.is_success,response.text
    return response.json()


def test_shelf_controls_and_historical_event(client):
    user=login(client)
    viewer=login(client,"spectator")
    w=submit(client,user).json()["id"]
    approve(client,w)
    initial=balance(client,user)
    assert info(client,w)["online"]
    assert client.get(D+"?status=online",headers=ADMIN).json()["total"]==1
    assert action(client,w,"hide").is_success
    assert action(client,w,"show",1).status_code==400
    assert client.get(B+"/works/feed").json()==[]
    assert client.get(B+"/rankings").json()==[]
    assert client.get(B+"/center/rankings").json()["items"]==[]
    assert client.get(A+"/rankings",headers=ADMIN).json()["items"]==[]
    assert client.get(B+"/events/1/submissions").json()["total"]==0
    assert client.get(B+f"/submissions/{w}").status_code==404
    assert client.post(B+f"/submissions/{w}/like",headers=viewer).status_code==400
    assert client.post(B+f"/submissions/{w}/referral?sender_id=1",headers=viewer).status_code==404
    assert action(client,w,"recycle",2).is_success
    assert client.get(D+"?status=bin",headers=ADMIN).json()["total"]==1
    assert action(client,w,"restore",3).is_success
    assert info(client,w)["hidden"]
    assert action(client,w,"show",4).is_success
    assert balance(client,user)==initial
    assert client.get(B+"/works/feed").json()[0]["id"]==w
    assert client.delete(A+"/programme/events/1",headers=ADMIN).is_success
    assert not info(client,w)["current"]
    assert client.get(D+"?scope=history",headers=ADMIN).json()["total"]==1
    assert client.get(B+"/works/feed").json()==[]
    assert client.get(B+"/rankings").json()==[]
    assert not client.get(B+f"/submissions/{w}").json()["event_available"]
    assert action(client,w,"home",5).status_code==400


def test_filters_recommendations_and_export(client):
    h=login(client)
    w=submit(client,h,title="=作品").json()["id"]
    approve(client,w)
    second=submit(client,h,title="另一件").json()["id"]
    approve(client,second)
    assert action(client,w,"home").is_success
    assert action(client,w,"popular",2).is_success
    assert action(client,w,"tag",3,"红梅").is_success
    for order in ("popular","latest"):
        assert client.get(B+"/works/feed?order="+order).json()[0]["id"]==w
    latest = client.get(B+"/works/feed?order=latest&prioritize_recommended=false&limit=1")
    assert [row["id"] for row in latest.json()] == [second]
    res=client.get(D+"?tag=红梅&view=works&status=home&event=1&mode=link",headers=ADMIN)
    assert res.json()["total"]==1
    assert client.get(D+"/options",headers=ADMIN).json()["tags"]==["红梅"]
    assert client.post(A+"/works/batch",headers=ADMIN,json={"action":"hide",
        "items":[dict(id=w,revision=4),dict(id=second,revision=0)]}).status_code==400
    assert info(client,w)["online"]
    stats=client.get(A+"/event-stats?view=stats",headers=ADMIN).json()
    assert stats[0]["total"]==2 and stats[0]["online"]==2 and stats[0]["authors"]==1
    res=client.get(D+"/export?tag=红梅",headers=ADMIN)
    with ZipFile(BytesIO(res.content)) as z:
        xml=z.read("xl/worksheets/sheet1.xml").decode()
        ElementTree.fromstring(xml)
        assert "=作品" in xml and "<f>" not in xml and "另一件" not in xml


def test_platform_find_and_review(client):
    h=login(client)
    w=client.post(B+"/submissions",headers=h,json=dict(event_id=1,title="视频",
        submit_mode="platform_find",finder_nickname="红梅阿姨")).json()["id"]
    assert client.get(D+"?mode=platform_find&q=红梅",headers=ADMIN).json()["total"]==1
    path=A+f"/submissions/{w}/review"
    body=dict(revision=0,action="approve",video_url="https://weixin.qq.com/sph/Sample123",feed_token="token/smoke-test")
    assert client.post(path,headers=ADMIN,json=body).is_success
    assert client.post(path,headers=ADMIN,json=body).status_code==400
    assert client.get(D+"?marker=test",headers=ADMIN).json()["total"]==1
    assert client.get(D+"?marker=other",headers=ADMIN).json()["total"]==0
    assert client.patch(A+f"/works/{w}",headers=ADMIN,json=dict(revision=1,title="红梅作品",description="简介")).is_success
    assert client.post(path,headers=ADMIN,json=dict(revision=2,action="reject",reason="核对链接")).is_success
    data=info(client,w)
    assert data["title"]=="红梅作品" and data["video_url"] and data["history"][-1]["note"]=="核对链接"
    assert len(data["history"])==3 and not data["upload_rewarded"]


def test_award_issue_and_redaction(client):
    w=submit(client,login(client)).json()["id"]
    approve(client,w)
    path=A+f"/awards/{w}"
    public=B+"/events/1/winners"
    def do(action,revision,**kw):
        return client.post(path,headers=ADMIN,json=dict(action=action,revision=revision,**kw))
    assert do("save",1,name="佳作",prize="纪念册",certificate="荣誉证书").is_success
    assert client.get(public).json()==[]
    assert do("publish",2).is_success
    assert do("issue",3,receipt="内部单号").is_success
    assert do("issue",4,receipt="重复").status_code==400
    assert do("save",4,name="其他").status_code==400
    assert client.get(public).json()[0]["name"]=="佳作"
    assert "内部单号" not in client.get(public).text
    assert info(client,w)["receipt"]=="内部单号"
    assert action(client,w,"hide",4).is_success
    assert client.get(public).json()==[]
    assert action(client,w,"show",5).is_success
    assert client.get(public).json()==[]
    assert do("publish",6).is_success
    assert client.get(D+"?view=awards&status=issued",headers=ADMIN).json()["total"]==1


def test_work_roles(client):
    w=submit(client,login(client)).json()["id"]
    for role in ["reviewer","editor","support"]:
        body=dict(username="desk-"+role,password="test-password-123")
        assert client.post(A+"/accounts",headers=ADMIN,json=dict(**body,role=role)).is_success
        login_result=client.post(A+"/auth/login",json=body).json()
        headers={"Authorization":"Bearer "+login_result["token"]}
        assert client.get(D,headers=headers).status_code==(403 if role=="support" else 200)
        if role!="support":
            assert ("receipt" in client.get(D+f"/{w}",headers=headers).json()) == (role=="editor")
        if role!="editor":
            assert client.post(A+"/works/batch",headers=headers,json=dict(action="hide",items=[dict(id=1,revision=0)])).status_code==403
            assert client.post(A+"/awards/1",headers=headers,json=dict(action="publish",revision=0)).status_code==403
        if role!="reviewer":
            assert client.post(A+"/submissions/1/review",headers=headers,json=dict(action="reject",reason="test")).status_code==403
