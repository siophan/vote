from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from app.models import AdminAccount, AdminAudit, OpcApplication, Promoter, User
from tests.conftest import ADMIN, TEST_DATABASE_URL, login

API = "/api/v1"
SUBMIT = API + "/opc/applications"
QUEUE = API + "/admin/opc/applications"
MINE = API + "/me/opc/applications/"
DATA = dict(type="OPC_MANAGER", real_name="测试甲", phone="13000000000",
            region=["浙江省", "杭州市", "西湖区"], community="云栖社区", direction="文化活动", note="合唱")


def check(client, row, **body):
    return client.post(f"{QUEUE}/{row['id']}/review", headers=ADMIN, json=body)


def test_review_retry_and_grant(client, db):
    user = login(client)
    assert client.post(SUBMIT, json=DATA).status_code == 401
    for change in [dict(real_name=" "), dict(phone="12"), dict(region=[]), dict(community=" "),
                   dict(type="admin"), dict(user_id=1), dict(direction="其他"), dict(note="x"*501)]:
        assert client.post(SUBMIT, headers=user, json=DATA | change).status_code == 400
    first = client.post(SUBMIT, headers=user, json=DATA).json()
    assert first["status"] == "pending"
    assert client.post(SUBMIT, headers=user, json=DATA).status_code == 409
    assert client.get(MINE + DATA["type"], headers=login(client, "other")).json()["application"] is None
    assert client.get(QUEUE, headers=user).status_code == 401
    assert client.get(QUEUE, headers=ADMIN).json()["items"][0]["phone"] == "130****0000"
    detail = client.get(f"{QUEUE}/{first['id']}", headers=ADMIN).json()
    assert detail["phone"] == DATA["phone"]
    assert client.post(API+"/admin/opc/promoters", headers=ADMIN, json=dict(
        user_id=detail["user_id"], type=DATA["type"], name="重复开通")).status_code == 409
    assert check(client, first, action="reject", reason=" ").status_code == 400
    assert check(client, first, action="reject", reason="请补充说明").status_code == 200
    assert check(client, first, action="approve").status_code == 409
    assert client.get(MINE+DATA["type"], headers=user).json()["application"]["reason"] == "请补充说明"
    second = client.post(SUBMIT, headers=user, json=DATA | dict(note="开展社区合唱活动")).json()
    assert second["id"] != first["id"]
    assert check(client, second, action="approve", channel_center_id=999999).status_code == 400
    assert check(client, second, action="approve", name="社区主理人").status_code == 200
    assert check(client, second, action="approve").status_code == 409
    assert client.post(SUBMIT, headers=user, json=DATA).status_code == 409
    dashboard = client.get(API+"/me/opc", headers=user).json()
    assert dashboard["manager"]["invite_code"].startswith("OPC")
    assert dashboard["manager"]["name"] == "社区主理人"
    assert dashboard["applications"]["OPC_MANAGER"]["status"] == "approved"
    assert client.get(QUEUE, headers=ADMIN).json()["counts"] == dict(approved=1, rejected=1)
    assert db.query(AdminAudit).filter(AdminAudit.resource.like("opc/applications/%/review")).count() == 2


def test_two_roles_and_permissions(client, db):
    user = login(client)
    channel = client.post(SUBMIT, headers=user, json=DATA | dict(type="CHANNEL_CENTER")).json()
    manager = client.post(SUBMIT, headers=user, json=DATA).json()
    account = db.get(AdminAccount, 1)
    account.role = "support"
    db.commit()
    assert client.get(QUEUE, headers=ADMIN).status_code == 403
    assert check(client, channel, action="approve").status_code == 403
    account.role = "commerce"
    db.commit()
    assert check(client, channel, action="approve").status_code == 200
    dashboard = client.get(API+"/me/opc", headers=user).json()
    center = dashboard["channel_center"]
    assert center["invite_code"].startswith("CHN")
    assert check(client, manager, action="approve", channel_center_id=center["id"]).status_code == 400
    assert dashboard["applications"]["OPC_MANAGER"]["status"] == "pending"
    other = client.post(SUBMIT, headers=login(client, "other"), json=DATA).json()
    assert check(client, other, action="approve", channel_center_id=center["id"]).status_code == 200
    assert client.get(QUEUE+"?type=CHANNEL_CENTER", headers=ADMIN).json()["counts"] == {"approved": 1}


def test_freeze_and_erasure(client, db):
    user = login(client)
    row = client.post(SUBMIT, headers=user, json=DATA).json()
    uid = db.get(OpcApplication, row["id"]).user_id
    applicant = db.get(User, uid)
    applicant.frozen = True
    db.commit()
    assert check(client, row, action="approve").status_code == 400
    assert not db.scalar(select(Promoter.id).where(Promoter.user_id == uid))
    applicant.frozen = False
    db.commit()
    assert client.delete(API+"/me", headers=user).is_success
    assert db.query(OpcApplication).count() == 0
    assert check(client, row, action="approve").status_code == 404


@pytest.mark.skipif(TEST_DATABASE_URL.startswith("sqlite"), reason="requires PostgreSQL locks")
def test_concurrent_review(client, db):
    user = login(client)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: client.post(SUBMIT, headers=user, json=DATA), range(2)))
        assert sorted(r.status_code for r in responses) == [200, 409]
        row = next(r.json() for r in responses if r.status_code == 200)
        reviews = pool.map(lambda _: check(client, row, action="approve"), range(2))
        assert sorted(r.status_code for r in reviews) == [200, 409]
    uid = db.get(OpcApplication, row["id"]).user_id
    assert db.query(Promoter).filter_by(user_id=uid).count() == 1
