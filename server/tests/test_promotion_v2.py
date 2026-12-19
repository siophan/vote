"""V2: preserve the original commercial source independently of invitation credit."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.models import AdminAccount, PromotionEvent, CommissionLedger, Invitation, Order, PromotionSource, UserAttribution
from app.routers import me, promotion
from app.services.opc import anniversary, _aware
from app.services.promotion import unpack
from tests.conftest import ADMIN, approve, balance, login, submit
from tests.test_cash_refund import _paid, _place
from tests.test_cash_shop import cash_product
from tests.test_opc_applications import DATA, SUBMIT, check
from tests.test_opc_third_review import _promoter

API = "/api/v1"


def scan(client, key, **entry):
    res = client.post(API+"/auth/login", json=dict(code="x", dev_openid=key, **entry))
    assert res.status_code == 200
    body = res.json()
    return body["user"], {"Authorization":"Bearer "+body["token"]}


def test_chain_before_first_purchase_and_direct_invites(client, db):
    center = _promoter(client, name="渠道", type="CHANNEL_CENTER")
    h = login(client, "manager")
    application = client.post(SUBMIT, json=DATA, headers=h).json()
    assert check(client, application, action="approve", channel_center_id=center["id"]).status_code == 200
    manager = client.get(API+"/me/opc", headers=h).json()["manager"]
    pid = manager["id"]
    report = f"{API}/admin/opc/promoters/{pid}/sources"
    source = manager["promotion_source"]
    assert len("s="+source) <= 32 and unpack(source) == (pid, 0)
    assert client.post(API+"/opc/bind", headers=h, json={"source":source}).status_code == 400
    users = []
    for key in "abcd":
        user, headers = scan(client, key, source=source, from_user_id=manager["user_id"])
        uid = user["id"]
        source = user["share_source"]
        assert unpack(source) == (pid, uid)
        assert db.get(PromotionSource, uid).promoter_id == pid
        assert db.get(UserAttribution, uid) is None
        invitation = db.get(Invitation, uid)
        if users:
            assert invitation.inviter_id == users[-1][0]
        else:
            assert invitation is None
        users.append((uid, headers, key))
    page = client.get(report, headers=ADMIN).json()
    assert (page["users"], page["orders"]) == (4, 0)
    assert {i["state"] for i in page["items"]} == {"待首单"}
    product = cash_product(db)
    for uid, headers, key in users:
        approve(client, submit(client, headers).json()["id"])
        assert db.get(UserAttribution, uid) is None
        _, _, order = _paid(client, db, openid=key, p=product)
        oid = order["id"]
        assert client.post(f"{API}/pay/mock/{oid}/succeed", headers=headers).status_code == 200
        db.expire_all()
        attr = db.get(UserAttribution, uid)
        assert attr.owner_promoter_id == pid
        assert _aware(attr.valid_until) == anniversary(_aware(attr.first_order_at))
        assert db.get(PromotionSource, uid) is None
        row = db.query(CommissionLedger).filter_by(order_id=oid).one()
        assert (row.manager_id, row.channel_id) == (pid, center["id"])
        assert client.post(API+"/opc/bind", headers=headers, json={"source":center["promotion_source"]}).status_code == 409
    assert [balance(client, u[1]) for u in users] == [820, 820, 820, 810]
    data = client.post(report+"/export?view=orders", headers=ADMIN).json()
    assert data["orders"] == data["users"] == len(data["items"]) == 4
    assert {r["uid"] for r in data["items"]} == {u[0] for u in users}
    assert all(r["participated"] for r in client.get(report, headers=ADMIN).json()["items"])
    events = client.get(report+"?view=history", headers=ADMIN).json()
    assert events["history"] == 8
    assert {r["action"] for r in events["items"]} == {"activated", "captured"}
    assert client.get(report, headers=h).status_code == 401
    db.get(AdminAccount, 1).role = "support"
    db.commit()
    assert client.post(report+"/export", headers=ADMIN).status_code == 403


def test_cap_and_personal_link_without_commercial_source(client, db):
    user, h = scan(client, "first")
    for i in range(4):
        u, new_h = scan(client, f"guest{i}", from_user_id=user["id"])
        assert u["share_source"] is None
        approve(client, submit(client, new_h).json()["id"])
        assert db.get(Invitation, u["id"]).status == ("capped" if i == 3 else "rewarded")
        assert balance(client, new_h) == 10
    assert balance(client, h) == 30
    assert client.get(API+"/me/invitations", headers=h).json()["items"][0]["status"] == "capped"
    assert not db.query(PromotionSource).count()


def test_earlier_order_never_moves_and_direct_channel(client, db):
    center = _promoter(client, name="渠道", type="CHANNEL_CENTER")
    other = _promoter(client, name="另一个", type="OPC_MANAGER")
    product = cash_product(db)
    h, earlier = _place(client, product, "early", flowers=0)
    uid = client.get(API+"/me", headers=h).json()["id"]
    bind = API+"/opc/bind"
    token = center["promotion_source"]
    bad = token[:-1] + ("A" if token[-1] != "A" else "B")
    assert client.post(bind, headers=h, json={"source":bad}).status_code == 400
    assert client.post(bind, headers=h, json={"source":token}).json()["state"] == "pending"
    quote = client.post(API+"/orders/quote", headers=h, json={"product_id":product.id}).json()
    assert quote["pending_promoter"] == "渠道"
    assert client.post(bind, headers=h, json={"source":other["promotion_source"]}).status_code == 409
    assert client.post(f"{API}/pay/mock/{earlier['id']}/succeed", headers=h).status_code == 200
    assert not db.get(UserAttribution, uid) and not db.query(CommissionLedger).count()
    _, _, order = _paid(client, db, "early", p=product)
    row = db.query(CommissionLedger).one()
    assert row.order_id == order["id"] and row.manager_id is None and row.channel_id == center["id"]
    assert row.channel_amt == Decimal("13.69")  # 24.90 - platform 9.96 - rounded risk 1.25
    assert db.get(Order, earlier["id"]).source_promoter_id is None
    assert anniversary(datetime(2024,2,29,tzinfo=UTC)) == datetime(2025,2,28,tzinfo=UTC)


def test_qr_versions_cache_and_deactivation(client, monkeypatch, tmp_path):
    actor = _promoter(client, name="推广", type="OPC_MANAGER")
    src = actor["promotion_source"]
    calls = []
    def image(scene, env):
        calls.append((scene, env))
        return env.encode(), "image/png"
    monkeypatch.setattr(me, "INVITE_QR_DIR", tmp_path)
    monkeypatch.setattr(me, "_invite_ready", lambda: True)
    monkeypatch.setattr(promotion, "mini_api", lambda: SimpleNamespace(scene_image=image))
    path = API+"/opc/qr/"+src+"?env="
    for env in ("trial", "release", "trial"):
        assert client.get(path+env).content == env.encode()
    assert calls == [("s="+src, "trial"), ("s="+src, "release")]
    assert client.patch(f"{API}/admin/opc/promoters/{actor['id']}", headers=ADMIN,
                        json={"status":"INACTIVE"}).status_code == 200
    assert client.get(path+"trial").status_code == 404
    assert scan(client, "inactive", source=src)[0]["share_source"] is None


def test_parallel_callbacks_activate_once(client, db):
    if db.bind.dialect.name != "postgresql":
        pytest.skip("PostgreSQL row locks")
    actor = _promoter(client, name="服务中心", type="CHANNEL_CENTER")
    user, _ = scan(client, "race", source=actor["promotion_source"])
    h, order = _place(client, cash_product(db), "race")
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: client.post(
            f"{API}/pay/mock/{order['id']}/succeed", headers=h).status_code, range(3)))
    assert results == [200] * 3
    db.expire_all()
    assert db.get(UserAttribution, user["id"]).owner_promoter_id == actor["id"]
    assert db.query(PromotionEvent).filter_by(action="activated").count() == 1
    assert db.query(CommissionLedger).filter_by(order_id=order["id"]).count() == 1


def test_parallel_approvals_respect_daily_cap(client, db):
    if db.bind.dialect.name != "postgresql":
        pytest.skip("PostgreSQL row locks")
    inviter, h = scan(client, "invite-race")
    ids = []
    for i in range(5):
        _, guest = scan(client, f"race{i}", from_user_id=inviter["id"])
        ids.append(submit(client, guest).json()["id"])
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(lambda sid: approve(client, sid), ids))
    db.expire_all()
    assert balance(client, h) == 30
    assert db.query(Invitation).filter_by(status="capped").count() == 2
