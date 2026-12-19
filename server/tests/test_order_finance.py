from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from io import BytesIO
from zipfile import ZipFile

import pytest

from app.models import (AdminAccount, AppSetting, CommissionBill, CommissionPosting, MonthlyTier, Order,
                        OrderFinance, Payment, Product, Promoter, utcnow)
from app.services import opc, settlements as svc
from tests.conftest import ADMIN, cash_quote, fund, login
from tests.test_opc_third_review import _promoter, _uid
from tests.test_shop import ADDRESS

API = "/api/v1"
ROOT = API + "/admin/opc/finance"
DAY = datetime(2040, 1, 10, 2, tzinfo=opc.BEIJING)


def example(client, db):
    ch = _promoter(client, type="CHANNEL_CENTER", name="渠道甲")
    manager = login(client, "manager")
    m = _promoter(client, type="OPC_MANAGER", name="主理人甲", channel_center_id=ch["id"],
                  user_id=_uid(client, manager))
    db.add(MonthlyTier(promoter_id=m["id"],stat_month=opc.prev_month_str(utcnow()),tier=2))
    product = Product(name="算例", price=0, kind="goods", cash_price=1000, max_deduct_cash=200,
                      cost_cents=500, shipping_cost_cents=100, buyer_shipping_cents=150, storefront=True)
    db.add(product)
    db.commit()
    user = login(client, "buyer")
    fund(client, user, 500)
    assert client.post(API+"/opc/bind", headers=user, json=dict(source=m["promotion_source"])).status_code == 200
    q = cash_quote(client, user, product.id)
    assert q["pay_amount"] == 950
    order = dict(product_id=product.id, expected_quote=q, address=ADDRESS)
    product.buyer_shipping_cents = 151
    db.commit()
    assert client.post(API+"/orders", headers=user, json=order).status_code == 409
    product.buyer_shipping_cents = 150
    db.commit()
    oid = client.post(API+"/orders", headers=user, json=order).json()["id"]
    product.cost_cents = 850
    product.shipping_cost_cents = 300
    db.get(Promoter, m["id"]).channel_center_id = None
    db.commit()
    assert client.post(f"{API}/pay/mock/{oid}/succeed", headers=user).status_code == 200
    o = db.get(Order, oid)
    o.status, o.completed_at = "completed", DAY-timedelta(days=10)
    db.commit()
    return oid, manager, m["id"], ch["id"]


def run(db, day=DAY):
    result = svc.close_due(db, day)
    db.commit()
    return result["count"]


def test_document_example_and_payout(client, db):
    oid, manager, pid, cid = example(client, db)
    detail = client.get(f"{ROOT}/orders/{oid}", headers=ADMIN).json()
    assert detail["receipt"] == 800 and detail["shipping_source"] == "template"
    assert [detail[k] for k in svc.KEYS] == [200,80,10,70,40]
    assert detail["tier"] == 2 and detail["channel"] == cid
    assert client.get(ROOT+"/orders",headers=ADMIN).json()["items"][0]["id"] == oid
    assert run(db, DAY-timedelta(days=1)) == 0
    assert run(db) == 1 and run(db) == 0
    bills = client.get(ROOT+"/bills", headers=ADMIN).json()["items"]
    assert {b["pid"]:b["due"] for b in bills} == {pid:70, cid:40}
    own = client.get(API+"/me/opc/bills", headers=manager, params=dict(pid=pid)).json()["items"]
    assert len(own) == 1 and "reference" not in own[0]
    bid = own[0]["id"]
    path = f"{ROOT}/bills/{bid}"
    assert client.get(path, headers=ADMIN).json()["items"][0]["rate"] == 35
    assert client.get(f"{API}/me/opc/bills/{bid}", headers=login(client, "other")).status_code == 404
    owner = _uid(client, manager)
    paid = dict(action="paid", expected_due=70, expected_owner_user_id=owner, reference="BANK-001")
    assert client.post(path, headers=ADMIN, json=paid).status_code == 400
    assert client.post(path, headers=ADMIN, json=dict(action="approve", expected_due=70, expected_owner_user_id=owner)).status_code == 200
    assert client.post(path, headers=ADMIN, json=paid).json()["state"] == "paid"
    assert client.post(path, headers=ADMIN, json=paid).status_code == 400
    for suffix in ["",f"?bid={bid}"]:
        x = client.post(ROOT+"/export"+suffix, headers=ADMIN)
        assert "主理人甲" in ZipFile(BytesIO(x.content)).read("xl/worksheets/sheet1.xml").decode()


def test_adjustments_immutable_and_no_double_refund(client, db):
    oid, _, pid, _ = example(client, db)
    path = f"{ROOT}/orders/{oid}"
    def change(kind, amount, ref, before=None):
        return client.post(path, headers=ADMIN, json=dict(kind=kind,amount=amount,
                           reference=ref,note="外部核实",before=before))
    assert change("shipping",0,"S0").json()["shipping"] == 0
    assert change("shipping",100,"S1").status_code == 400
    assert change("shipping",100,"S1",0).json()["shipping_source"] == "actual"
    assert change("partial",50,"R0").json()["profit"] == 150
    assert change("partial",50,"R0").json()["profit"] == 150
    assert run(db) == 1
    original = db.get(CommissionPosting,(oid,"2040-01")).figures
    assert change("shipping",0,"S2",100).status_code == 400
    assert change("partial",50,"R1").json()["status"] == "adjusting"
    assert run(db,DAY.replace(month=2)) == 1
    assert db.get(CommissionPosting,(oid,"2040-02")).figures["delta"]["net_profit"] == -50
    assert client.post(f"{API}/admin/orders/{oid}/refund",headers=ADMIN).status_code == 200
    assert db.query(Payment).filter_by(order_id=oid,kind="refund").one().amount == 850
    assert run(db,DAY.replace(month=3)) == 1
    assert run(db,DAY.replace(month=4)) == 0
    assert client.get(path, headers=ADMIN).json()["status"] == "reversed"
    assert db.get(CommissionPosting,(oid,"2040-01")).figures == original
    bills=db.query(CommissionBill).filter_by(promoter_id=pid).order_by(CommissionBill.period).all()
    assert sum(b.amount for b in bills)==0 and bills[-1].carry==bills[-2].amount


def test_window_dispute_and_cross_month(client, db):
    oid, _, _, _ = example(client, db)
    o = db.get(Order,oid)
    o.completed_at = DAY-timedelta(days=6)
    db.commit()
    assert run(db)==0
    db.add(AppSetting(key=f"after-sale:{oid}",value={"status":"accepted"}))
    db.commit()
    assert run(db,DAY.replace(month=2))==0
    db.get(AppSetting,f"after-sale:{oid}").value={"status":"rejected"}
    db.commit()
    assert run(db,DAY.replace(month=3))==1
    assert db.get(OrderFinance,oid).posted_period=="2040-03"


def test_no_early_release_and_zero_profit(client,db):
    oid, _, pid, _ = example(client, db)
    db.get(Promoter,pid).status="INACTIVE"
    db.commit()
    assert run(db)==0
    row = client.get(API+"/admin/opc/ledgers",headers=ADMIN).json()["items"][0]
    assert row["status"]=="pending_hold"
    assert client.post(API+f"/admin/opc/ledgers/{row['id']}/release",headers=ADMIN).status_code==400
    db.get(Promoter,pid).status="ACTIVE"
    db.commit()
    client.post(f"{ROOT}/orders/{oid}",headers=ADMIN,
                json=dict(kind="shipping",amount=500,reference="F1",note="运费"))
    assert run(db,DAY.replace(month=2))==0
    assert not db.query(CommissionBill).count()


def test_pg_close_overlap(client,db,session_factory):
    if db.bind.dialect.name != "postgresql":
        pytest.skip("PostgreSQL advisory lock")
    example(client, db)
    def worker(_):
        with session_factory() as session:
            return run(session)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(worker, range(2)))==[0,1]
    assert db.query(CommissionBill).count()==2


def test_console_permission_and_partial_balance(client, db):
    oid, _, _, _ = example(client, db)
    data = dict(kind="partial", amount=60, note="凭证已核实", reference="R-permissions")
    path = f"{ROOT}/orders/{oid}"
    def role(name):
        db.get(AdminAccount, 1).role = name
        db.commit()
    role("support")
    assert client.get(path, headers=ADMIN).status_code == 403
    role("commerce")
    assert client.post(path, headers=ADMIN, json=data).status_code == 403
    assert client.post(ROOT+"/close", headers=ADMIN).status_code == 403
    assert client.post(path, headers=ADMIN, json=dict(data,kind="shipping")).status_code == 200
    role("admin")
    assert client.post(path, headers=ADMIN, json=data).status_code == 200
    buyer = login(client, "buyer")
    rows = client.get(API+"/me/orders", headers=buyer).json()
    item = (rows if isinstance(rows, list) else rows["items"])[0]
    assert item["buyer_shipping_cents"] == 150 and item["refund_cents"] == 60
    assert "cost" not in item
    assert client.post(path, headers=ADMIN, json=dict(data,amount=70)).status_code == 400


def test_direct_channel_excludes_current_month_and_uses_fixed_template(client, db):
    p = _promoter(client, type="CHANNEL_CENTER", name="自营")
    buyer=login(client,"direct")
    assert client.post(API+"/opc/bind",headers=buyer,json={"source":p["promotion_source"]}).status_code==200
    from tests.test_cash_refund import _paid
    _, _, created = _paid(client,db,"direct")
    o=db.get(Order,created["id"])
    o.status, o.completed_at, o.paid_at = "completed", DAY-timedelta(days=8), DAY-timedelta(days=9)
    db.commit()
    assert run(db)==0
    assert run(db,DAY.replace(month=2))==1
    bill=db.query(CommissionBill).one()
    assert bill.promoter_id == p["id"] and bill.amount == 1369
    assert db.query(CommissionPosting).one().figures["total"]["manager_amt"] == 0
