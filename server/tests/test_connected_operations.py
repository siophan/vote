from copy import deepcopy
from decimal import Decimal

from sqlalchemy import select

from app.models import Product
from app.services.opc import calc_commission, resolve_tier
from tests.conftest import ADMIN, approve, balance, fund, login, submit
from tests.test_shop import ADDRESS
from tests.test_cash_refund import _paid, _rows, _stock, refund_error  # noqa: F401
from tests.test_cash_shop import cash_product

API = "/api/v1"


def apply(client, h, oid):
    return client.post(f"{API}/orders/{oid}/after-sale", headers=h, json={"reason":"商品有破损"})


def handle(client, oid, case, action, note=""):
    return client.post(f"{API}/admin/orders/{oid}/after-sale", headers=ADMIN,
                       json={"action":action, "case_id":case["id"], "note":note})


def test_cash_after_sale(client, db, refund_error):
    p,h,o = _paid(client,db)
    oid = o["id"]
    before = balance(client,h)
    assert apply(client, login(client,"other"), oid).status_code == 404
    case = apply(client,h,oid).json()
    assert client.get(API+"/admin/stats",headers=ADMIN).json()["pending_after_sales"] == 1
    assert apply(client,h,oid).status_code == 400
    assert client.get(API+"/admin/orders?status=after_sale",headers=ADMIN).json()["items"][0]["after_sale"] == case
    assert client.post(f"{API}/orders/{oid}/cancel", headers=h).status_code == 400
    for action in ["ship","refund"]:
        assert client.post(f"{API}/admin/orders/{oid}/{action}", headers=ADMIN).status_code == 400
    assert handle(client,oid,case,"approve").status_code == 400
    assert handle(client,oid,case,"accept").status_code == 200
    assert handle(client,oid,case,"reject"," ").status_code == 400
    assert handle(client,oid,case,"reject","请补充说明").json()["status"] == "rejected"
    second = apply(client,h,oid).json()
    assert handle(client,oid,case,"accept").status_code == 400
    assert handle(client,oid,second,"accept").status_code == 200
    assert handle(client,oid,second,"approve").json()["status"] == "failed"
    assert handle(client,oid,second,"approve").status_code == 400
    refund_error.undo()
    retry = f"{API}/admin/orders/{oid}/refund/retry"
    assert client.post(retry, headers=ADMIN).json()["status"] == "refunded"
    assert client.post(retry, headers=ADMIN).status_code == 400
    assert _stock(db,p.id) == 10 and balance(client,h) == before + 1500
    assert len(_rows(db,oid,"refund")) == 1
    result = client.get(API+"/me/orders",headers=h).json()[0]["after_sale"]
    assert result["status"] == "refunded" and len(result["history"]) == 9
    assert client.get(API+"/admin/orders?status=after_sale",headers=ADMIN).json()["total"] == 0
    assert client.get(API+"/admin/orders?status=after_history",headers=ADMIN).json()["total"] == 1


def test_redeem_sale(client,db):
    h = login(client)
    p = db.scalar(select(Product).where(Product.kind=="goods",Product.cash_price==0,Product.active.is_(True)))
    stock = p.stock
    fund(client,h, p.price)
    oid = client.post(API + "/orders", headers=h, json={"product_id": p.id, "address": ADDRESS}).json()["id"]
    case = apply(client,h,oid).json()
    handle(client,oid,case,"accept")
    assert handle(client,oid,case,"approve").json()["status"] == "refunded"
    assert handle(client,oid,case,"approve").status_code == 400
    assert _stock(db,p.id) == stock and balance(client,h)==p.price


def test_shipped_cash_sale(client,db):
    p,h,o = _paid(client,db)
    oid = o["id"]
    ship = client.post(f"{API}/admin/orders/{oid}/ship",headers=ADMIN,json={"logistics_type":4})
    assert ship.status_code == 200, ship.text
    case = apply(client,h,oid).json()
    assert client.post(f"{API}/orders/{oid}/confirm", headers=h).status_code == 400
    handle(client,oid,case,"accept")
    assert handle(client,oid,case,"approve").json()["status"] == "refunded"
    assert _stock(db,p.id) == 9


def test_store_config(client,db):
    h = login(client)
    p = cash_product(db)
    charity = db.scalar(select(Product).where(Product.kind=="charity"))
    path = API+"/admin/content/storefront"
    cfg = client.get(path,headers=ADMIN).json()
    data = cfg["content"]
    data.update(cash_enabled=False, flower_enabled=False, flower_categories=["新分类"],projects=[
        dict(product_id=charity.id,progress="已送达",result="公示",published=False)])
    assert client.put(path,headers=ADMIN,json=cfg).status_code == 200
    assert client.post(API + "/orders", headers=h, json={"product_id": p.id, "address": ADDRESS}).status_code == 400
    calendar = client.get(API+"/seasons").json()
    assert calendar["home_gifts"] == [] and all(not c["reward_text"] for c in calendar["events"])
    assert all(not item["reward_text"] for item in client.get(API+"/events").json()["items"])
    assert client.get(API+"/content/storefront").json()["content"]["projects"] == []
    assert not any(x["cash_price"] for x in client.get(API+"/products").json())
    cfg["revision"] += 1
    data["projects"][0]["published"] = True
    assert client.put(path,headers=ADMIN,json=cfg).status_code == 200
    assert client.get(API+"/content/storefront").json()["content"]["projects"][0]["result"]=="公示"
    charity.active=False
    db.commit()
    assert client.get(API+"/content/storefront").json()["content"]["projects"] == []


def test_policy_versions(client,db):
    path = API+"/admin/content/distribution"
    cfg = client.get(path,headers=ADMIN).json()
    assert [cfg["content"][k] for k in ("platform","risk","pool")] == [40,5,55]
    invalid = deepcopy(cfg)
    invalid["content"]["tiers"][1]["min_gmv"] = 0
    assert client.put(path,headers=ADMIN,json=invalid).status_code==400
    cfg["content"]["platform"]=38
    assert client.put(path,headers=ADMIN,json=cfg).status_code==400
    cfg["content"]["risk"]=7
    cfg["content"]["tiers"][1]["min_gmv"]=40000
    assert client.put(path,headers=ADMIN,json=cfg).status_code==200
    assert client.put(path,headers=ADMIN,json=cfg).status_code==400
    assert resolve_tier(41000,cfg["content"])==2
    assert calc_commission(100,"MANAGER",2,cfg["content"]).manager_amt == Decimal("35")
    channel = client.post(API+"/admin/opc/promoters", headers=ADMIN,
                          json=dict(type="CHANNEL_CENTER", name="渠道")).json()
    assert client.post(API+"/opc/bind", headers=login(client, "user_a"),
                       json={"source":channel["promotion_source"]}).status_code == 200
    _,h,_ = _paid(client,db)
    assert client.get(API+"/me/opc",headers=h).json()["rules_summary"]["platform_rate"]=="38%"
    previous = client.get(path+"/versions",headers=ADMIN).json()[0]
    previous["revision"]=1
    assert client.put(path,headers=ADMIN,json=previous).status_code==200
    row = client.get(API+"/admin/opc/ledgers",headers=ADMIN).json()["items"][0]
    assert row["revision"]==1 and row["platform_amt"]=="9.46"


def test_new_permissions_and_share(client,db):
    client.post(API+"/admin/accounts",headers=ADMIN,json={
        "username":"test-editor","password":"editor-fixture-pass","role":"editor"})
    token=client.post(API+"/admin/auth/login",json={"username":"test-editor","password":"editor-fixture-pass"}).json()["token"]
    scoped={"Authorization":"Bearer "+token}
    for path in ["/admin/content/distribution","/admin/content/storefront","/admin/orders?status=after_sale"]:
        assert client.get(API+path,headers=scoped).status_code==403
    path=API+"/admin/content/guide"
    cfg=client.get(path,headers=scoped).json()
    cfg["content"]["hint"]="新手引导"
    assert client.put(path,headers=scoped,json=cfg).status_code==200
    assert client.get(API+"/content/guide").json()["content"]["hint"]=="新手引导"
    from app.models import Event
    db.get(Event,1).share_template = "{作品} 来自 {赛事}"
    db.commit()
    work=submit(client,login(client)).json()
    approve(client,work["id"])
    detail=client.get(API+"/submissions/"+str(work["id"])).json()
    assert detail["share_template"]=="{作品} 来自 {赛事}"


def test_after_sale_manual_verification(client, db, refund_error):
    p,h,o = _paid(client,db)
    oid = o["id"]
    before = balance(client,h)
    case = apply(client,h,oid).json()
    handle(client,oid,case,"accept")
    assert handle(client,oid,case,"approve").json()["status"] == "failed"
    path = f"{API}/admin/orders/{oid}/refund/mark-offline"
    note = {"note":"测试商户核实记录"}
    assert client.post(path,headers=ADMIN,json=note).status_code == 200
    assert client.post(path,headers=ADMIN,json=note).status_code == 400
    assert client.post(f"{API}/admin/orders/{oid}/refund/retry",headers=ADMIN).status_code == 400
    info=client.get(API+"/me/orders",headers=h).json()[0]["after_sale"]
    assert info["status"]=="refunded" and "线下" in info["history"][-1]["note"]
    assert note["note"] not in str(info)
    assert _stock(db,p.id)==10 and balance(client,h)==before+1500


def test_after_sale_concurrency(client, db, session_factory):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from types import SimpleNamespace

    import pytest
    from fastapi import HTTPException
    from app.services.after_sales import review, Decision

    if db.bind.dialect.name != "postgresql":
        pytest.skip("requires PostgreSQL row locks")
    p,h,o = _paid(client,db)
    oid=o["id"]
    before=balance(client,h)
    case=apply(client,h,oid).json()
    handle(client,oid,case,"accept")
    barrier=Barrier(2)
    def approve_once(_):
        with session_factory() as connection:
            barrier.wait(timeout=5)
            try:
                review(connection, SimpleNamespace(id=1), oid, Decision(case_id=case["id"],action="approve"))
                return 200
            except HTTPException as exc:
                return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(approve_once,range(2))) == [200,400]
    assert len(_rows(db,oid,"refund"))==1
    assert _stock(db,p.id)==10 and balance(client,h)==before+1500
