from tests.conftest import ADMIN, login
from tests.test_shop import ADDRESS, _product, _rich_user


def test_delete_account_wipes_profile_and_releases_openid(client, db):
    h = login(client, "leaver")
    client.patch("/api/v1/me", json={"nickname": "桂香阿姨", "city": "苏州", "community": "幸福里"}, headers=h)
    old_id = client.get("/api/v1/me", headers=h).json()["id"]

    r = client.delete("/api/v1/me", headers=h)
    assert r.status_code == 200 and r.json() == {"ok": True}

    # the old token no longer works, not even on optional-auth reads
    assert client.get("/api/v1/me", headers=h).status_code == 401
    assert client.post("/api/v1/me/checkin", headers=h).status_code == 401
    assert client.get("/api/v1/events", headers=h).status_code == 200

    from app.models import User

    db.expire_all()
    gone = db.get(User, old_id)
    assert gone.deleted_at is not None and gone.frozen
    assert gone.nickname == "已注销用户" and gone.city == "" and gone.community == "" and gone.avatar_url is None
    assert gone.openid != "leaver" and gone.unionid is None

    # logging in again with the same WeChat account makes a brand-new user
    again = login(client, "leaver")
    me = client.get("/api/v1/me", headers=again).json()
    assert me["id"] != old_id and me["nickname"] == "银龄生活家" and me["flower_balance"] == 0

    # admins cannot unfreeze a deleted account
    r = client.post(f"/api/v1/admin/users/{old_id}/freeze", json={"frozen": False}, headers=ADMIN)
    assert r.status_code == 400 and r.json()["detail"] == "该用户已注销"


def test_delete_requires_login(client):
    assert client.delete("/api/v1/me").status_code == 401


def test_delete_refused_with_open_order(client, db):
    h = _rich_user(client, db, "shopper")
    belt = _product(client, "艾草暖腰带")
    order = client.post("/api/v1/orders", json={"product_id": belt["id"], "address": ADDRESS}, headers=h).json()
    assert order["status"] == "pending_shipment"

    r = client.delete("/api/v1/me", headers=h)
    assert r.status_code == 400 and "未完成的订单" in r.json()["detail"]
    assert client.get("/api/v1/me", headers=h).status_code == 200

    # once the order is cancelled the account can go
    assert client.post(f"/api/v1/orders/{order['id']}/cancel", headers=h).status_code == 200
    assert client.delete("/api/v1/me", headers=h).status_code == 200


def test_delete_refused_with_open_after_sale(client, db):
    """A completed order is closed, but an after-sale case on it still owes the user a
    refund: deletion waits until the case is settled."""
    h = _rich_user(client, db, "aftersale")
    belt = _product(client, "艾草暖腰带")
    oid = client.post("/api/v1/orders", json={"product_id": belt["id"], "address": ADDRESS}, headers=h).json()["id"]
    assert client.post(f"/api/v1/admin/orders/{oid}/ship", headers=ADMIN, json={}).status_code == 200
    assert client.post(f"/api/v1/orders/{oid}/confirm", headers=h).json()["status"] == "completed"
    case = client.post(f"/api/v1/orders/{oid}/after-sale", headers=h, json={"reason": "破损"}).json()
    assert case["status"] == "pending"

    for action in ("accept", None):
        r = client.delete("/api/v1/me", headers=h)
        assert r.status_code == 400 and "售后" in r.json()["detail"]
        assert client.get("/api/v1/me", headers=h).status_code == 200
        if action:
            r = client.post(f"/api/v1/admin/orders/{oid}/after-sale", headers=ADMIN,
                            json={"action": action, "case_id": case["id"]})
            assert r.status_code == 200, r.text

    # once the case is settled the account can go
    r = client.post(f"/api/v1/admin/orders/{oid}/after-sale", headers=ADMIN,
                    json={"action": "approve", "case_id": case["id"]})
    assert r.status_code == 200 and r.json()["status"] == "refunded"
    assert client.delete("/api/v1/me", headers=h).status_code == 200


def test_delete_deactivates_the_users_opc_identity(client, db):
    """docs/bugs.md #2: a deleted promoter must not earn or bind new customers."""
    from app.models import Promoter, User

    h = login(client, "promoter-leaver")
    uid = client.get("/api/v1/me", headers=h).json()["id"]
    r = client.post("/api/v1/admin/opc/promoters", headers=ADMIN, json={
        "name": "主理人甲", "type": "OPC_MANAGER", "user_id": uid, "invite_code": "OPCLEAVER1",
    })
    assert r.status_code == 200, r.text
    pid = r.json()["id"]

    assert client.delete("/api/v1/me", headers=h).status_code == 200
    db.expire_all()
    assert db.get(Promoter, pid).status == "INACTIVE"

    # the published code no longer binds new users
    newcomer = login(client, "newcomer-after-leave")
    r = client.post("/api/v1/opc/bind", json={"invite_code": "OPCLEAVER1"}, headers=newcomer)
    assert r.status_code == 400

    # operators cannot switch it back on while it still points at the deleted account
    r = client.patch(f"/api/v1/admin/opc/promoters/{pid}", json={"status": "ACTIVE"}, headers=ADMIN)
    assert r.status_code == 400 and "已注销" in r.json()["detail"]
    db.expire_all()
    assert db.get(Promoter, pid).status == "INACTIVE"

    # ...but can once it is moved to another user
    heir = login(client, "promoter-heir")
    heir_id = client.get("/api/v1/me", headers=heir).json()["id"]
    r = client.patch(f"/api/v1/admin/opc/promoters/{pid}",
                     json={"status": "ACTIVE", "user_id": heir_id}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ACTIVE" and r.json()["user_id"] == heir_id
    assert db.get(User, uid) is not None
