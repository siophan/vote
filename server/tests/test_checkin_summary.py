from datetime import date, timedelta

from sqlalchemy import select

from app.models import FlowerLedger, User
from app.rules import china_day
from tests.conftest import approve, balance, fund, login, submit

DEBT_MSG = "账户有待处理的小红花欠款"


def _uid(client, h) -> int:
    return client.get("/api/v1/me", headers=h).json()["id"]


def _checkin(client, h):
    r = client.post("/api/v1/me/checkin", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _set_day(monkeypatch, day: date):
    for mod in ("checkins", "flower_summary", "likes", "submissions"):
        monkeypatch.setattr(f"app.services.{mod}.china_day", lambda now=None: day)


def _checkin_rows(db, uid):
    db.expire_all()
    return db.scalars(
        select(FlowerLedger).where(FlowerLedger.user_id == uid, FlowerLedger.reason == "checkin")
    ).all()


def test_checkin_once_per_day(client, db):
    h = login(client)
    first = _checkin(client, h)
    assert first == {"bonus": 2, "flower_balance": 2, "recorded": True}
    assert _checkin(client, h) == {"bonus": 0, "flower_balance": 2, "recorded": True}
    rows = _checkin_rows(db, _uid(client, h))
    assert len(rows) == 1 and rows[0].delta == 2 and rows[0].idem_key == f"checkin:{_uid(client, h)}:{china_day()}"
    items = client.get("/api/v1/flowers/ledger", headers=h).json()["items"]
    assert items[0]["reason"] == "checkin" and items[0]["reason_text"] == "每日打卡"


def test_checkin_next_day(client, db, monkeypatch):
    h = login(client)
    day = china_day()
    _set_day(monkeypatch, day)
    assert _checkin(client, h)["bonus"] == 2
    _set_day(monkeypatch, day + timedelta(days=1))
    assert _checkin(client, h)["bonus"] == 2
    assert len(_checkin_rows(db, _uid(client, h))) == 2


def test_frozen_checkin_zero(client, db):
    h = login(client)
    u = db.get(User, _uid(client, h))
    u.frozen = True
    db.commit()
    assert _checkin(client, h) == {"bonus": 0, "flower_balance": 0, "recorded": False}
    assert _checkin_rows(db, u.id) == []


def test_summary_shape_and_values(client, monkeypatch):
    _set_day(monkeypatch, china_day())
    author = login(client, "author")
    sids = []
    for event_id in (1, 2, 3, 4):
        sid = submit(client, author, event_id=event_id).json()["id"]
        approve(client, sid)
        sids.append(sid)
    h = login(client, "fan")
    fresh = client.get("/api/v1/me/flowers/summary", headers=h).json()
    assert fresh == {
        "balance": 0, "debt": 0,
        "today": {"checked_in": False, "uploads_rewarded": 0, "upload_limit": 3, "liker_flowers": 0, "liker_cap": 5},
        "streak": {"days": 0, "cycle_day": 0, "next_bonus": 0, "today_counted": False},
        "invites": {"pending": 0, "rewarded": 0, "capped": 0, "skipped": 0},
    }
    _checkin(client, h)
    mine = submit(client, h, event_id=1).json()["id"]
    approve(client, mine)
    for sid in sids:
        assert client.post(f"/api/v1/submissions/{sid}/like", json={}, headers=h).status_code == 200
    s = client.get("/api/v1/me/flowers/summary", headers=h).json()
    assert s["today"] == {
        "checked_in": True, "uploads_rewarded": 1, "upload_limit": 3, "liker_flowers": 2, "liker_cap": 5,
    }
    assert s["streak"] == {"days": 1, "cycle_day": 1, "next_bonus": 3, "today_counted": True}
    assert s["balance"] == 2 + 10 + 2 and s["debt"] == 0


def test_summary_streak_last_day_yesterday(client, monkeypatch):
    today = china_day()
    h = login(client, "streaker")
    _set_day(monkeypatch, today - timedelta(days=1))
    approve(client, submit(client, h, event_id=1).json()["id"])
    _set_day(monkeypatch, today)
    s = client.get("/api/v1/me/flowers/summary", headers=h).json()["streak"]
    # yesterday counted, today not yet: today's upload is position 2 (worth 3)
    assert s == {"days": 1, "cycle_day": 1, "next_bonus": 3, "today_counted": False}
    approve(client, submit(client, h, event_id=2).json()["id"])
    s = client.get("/api/v1/me/flowers/summary", headers=h).json()["streak"]
    assert s == {"days": 2, "cycle_day": 2, "next_bonus": 5, "today_counted": True}


def test_my_invitations(client):
    inviter = login(client, "inviter")
    inviter_id = _uid(client, inviter)
    ids = {}
    for name in ("kid_a", "kid_b"):
        r = client.post("/api/v1/auth/login", json={"code": "x", "dev_openid": name, "from_user_id": inviter_id})
        ids[name] = r.json()["user"]["id"]
    kid_a = {"Authorization": f"Bearer {client.post('/api/v1/auth/login', json={'code': 'x', 'dev_openid': 'kid_a'}).json()['token']}"}
    approve(client, submit(client, kid_a).json()["id"])

    r = client.get("/api/v1/me/invitations", headers=inviter)
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 2
    by_id = {i["invitee"]["id"]: i for i in body["items"]}
    assert by_id[ids["kid_a"]]["status"] == "rewarded" and by_id[ids["kid_a"]]["rewarded_at"] is not None
    assert by_id[ids["kid_b"]]["status"] == "pending" and by_id[ids["kid_b"]]["rewarded_at"] is None
    assert set(by_id[ids["kid_b"]]["invitee"]) == {"id", "nickname", "avatar_url"}
    assert by_id[ids["kid_b"]]["created_at"]
    s = client.get("/api/v1/me/flowers/summary", headers=inviter).json()
    assert s["invites"] == {"pending": 1, "rewarded": 1, "capped": 0, "skipped": 0}
    assert client.get("/api/v1/me/invitations", headers=kid_a).json() == {"items": [], "total": 0}
    assert client.get("/api/v1/me/invitations").status_code == 401


def test_public_rules(client):
    r = client.get("/api/v1/flower-rules")
    assert r.status_code == 200
    body = r.json()
    assert body["version"] == 1 and body["rules"]["upload"]["amount"] == 10
    assert body["rules"]["streak"]["day_bonus"]["2"] == 3
    assert "risk" not in body["rules"]
    assert set(body["rules"]) == {"upload", "streak", "invite", "like", "share", "checkin"}


def test_ledger_shows_debt(client, db):
    h = login(client)
    assert client.get("/api/v1/flowers/ledger", headers=h).json()["debt"] == 0
    u = db.get(User, _uid(client, h))
    u.flower_debt = 7
    db.commit()
    assert client.get("/api/v1/flowers/ledger", headers=h).json()["debt"] == 7
    me = client.get("/api/v1/me", headers=h).json()
    assert me["flower_debt"] == 7 and me["frozen"] is False
    assert client.get("/api/v1/me/flowers/summary", headers=h).json()["debt"] == 7


def test_order_blocked_with_debt(client, db):
    h = login(client)
    fund(client, h, 5000)
    u = db.get(User, _uid(client, h))
    u.flower_debt = 3
    db.commit()
    r = client.post("/api/v1/orders", json={"product_id": 1, "quantity": 1}, headers=h)
    assert r.status_code == 400 and r.json()["detail"] == DEBT_MSG
    assert balance(client, h) == 5000
