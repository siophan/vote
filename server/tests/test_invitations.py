from sqlalchemy import select

from app.models import FlowerLedger, Invitation
from app.services.invitations import invalidate_invitation
from tests.conftest import ADMIN, approve, balance, login, submit


def _uid(client, h) -> int:
    return client.get("/api/v1/me", headers=h).json()["id"]


def _login_from(client, openid, from_user_id):
    r = client.post("/api/v1/auth/login", json={"code": "x", "dev_openid": openid, "from_user_id": from_user_id})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}, r.json()["user"]["id"]


def _invitations(db):
    db.expire_all()
    return db.scalars(select(Invitation).order_by(Invitation.invitee_id)).all()


def _entries(db, reason):
    db.expire_all()
    return db.scalars(select(FlowerLedger).where(FlowerLedger.reason == reason)).all()


def test_invite_binds_only_on_signup(client, db):
    inviter = login(client, "inviter")
    old = login(client, "old_user")
    _login_from(client, "old_user", _uid(client, inviter))
    assert _invitations(db) == []
    _, new_id = _login_from(client, "new_user", _uid(client, inviter))
    invs = _invitations(db)
    assert [(i.invitee_id, i.inviter_id, i.status) for i in invs] == [(new_id, _uid(client, inviter), "pending")]
    _login_from(client, "new_user", _uid(client, old))  # relogin does not rebind
    assert _invitations(db)[0].inviter_id == _uid(client, inviter)


def test_invite_self_or_unknown_ignored(client, db):
    _login_from(client, "ghost_inviter", 99999)
    # the next user created gets id 2; claim to be invited by themselves
    login(client, "first")
    _, new_id = _login_from(client, "selfie", 3)
    assert new_id == 3
    assert _invitations(db) == []


def test_invite_frozen_inviter_ignored(client, db):
    from app.models import User
    inviter = login(client, "inviter")
    db.get(User, _uid(client, inviter)).frozen = True
    db.commit()
    _login_from(client, "new_user", _uid(client, inviter))
    assert _invitations(db) == []


def test_invite_rewards_on_first_approval(client, db):
    inviter = login(client, "inviter")
    h, new_id = _login_from(client, "new_user", _uid(client, inviter))
    sid = submit(client, h).json()["id"]
    approve(client, sid)
    assert balance(client, inviter) == 10
    assert balance(client, h) == 10  # ordinary submission only
    (inv,) = _invitations(db)
    assert inv.status == "rewarded" and inv.first_submission_id == sid and inv.rewarded_at is not None
    (e,) = _entries(db, "invite_reward")
    assert (e.idem_key, e.ref_type, e.ref_id) == (f"invite:{new_id}", "user", new_id)
    assert not _entries(db, "invitee_bonus")


def test_invite_second_approval_no_extra(client, db):
    inviter = login(client, "inviter")
    h, _ = _login_from(client, "new_user", _uid(client, inviter))
    approve(client, submit(client, h).json()["id"])
    approve(client, submit(client, h, event_id=2).json()["id"])
    assert balance(client, inviter) == 10
    assert len(_entries(db, "invite_reward")) == 1 and not _entries(db, "invitee_bonus")


def test_invalidate_invitation_claws_back(client, db):
    inviter = login(client, "inviter")
    h, new_id = _login_from(client, "new_user", _uid(client, inviter))
    approve(client, submit(client, h).json()["id"])
    inv = invalidate_invitation(db, new_id, "刷量")
    db.commit()
    assert inv.status == "invalid"
    assert balance(client, inviter) == 0
    assert balance(client, h) == 10  # upload reward stays
    invalidate_invitation(db, new_id, "again")  # idempotent
    db.commit()
    assert balance(client, inviter) == 0 and balance(client, h) == 10


def _login_from(client, openid, from_user_id):
    r = client.post("/api/v1/auth/login", json={"code": "x", "dev_openid": openid, "from_user_id": from_user_id})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}, r.json()["user"]["id"]


def test_no_invite_reward_for_a_frozen_or_deleted_invitee(client):
    a = login(client, "inviter_fd")
    aid = client.get("/api/v1/me", headers=a).json()["id"]
    frozen, frozen_id = _login_from(client, "invitee_frozen", aid)
    sid = submit(client, frozen).json()["id"]
    r = client.post(f"/api/v1/admin/users/{frozen_id}/freeze", json={"frozen": True, "reason": "刷量"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    approve(client, sid)
    deleted, _ = _login_from(client, "invitee_deleted", aid)
    sid = submit(client, deleted).json()["id"]
    assert client.delete("/api/v1/me", headers=deleted).status_code == 200
    result = client.post(f"/api/v1/admin/submissions/{sid}/review", headers=ADMIN,
                         json={"action": "approve", "feed_token": "deleted"})
    assert result.status_code == 400 and "注销" in result.json()["detail"]
    assert balance(client, a) == 0


def test_deleting_and_signing_up_again_does_not_pay_the_invite_twice(client):
    a = login(client, "inviter_again")
    aid = client.get("/api/v1/me", headers=a).json()["id"]
    b, _ = _login_from(client, "invitee_again", aid)
    approve(client, submit(client, b).json()["id"])
    paid = balance(client, a)
    assert paid > 0
    assert client.delete("/api/v1/me", headers=b).status_code == 200
    b2, _ = _login_from(client, "invitee_again", aid)  # same WeChat account, same invite link
    approve(client, submit(client, b2).json()["id"])
    assert balance(client, a) == paid
    assert all(e["reason"] != "invitee_bonus" for e in client.get("/api/v1/flowers/ledger", headers=b2).json()["items"])
