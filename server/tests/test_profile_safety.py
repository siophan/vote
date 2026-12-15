"""Regression tests for the third 12-16 review (profile writes, account deletion)."""
import io

import pytest
from PIL import Image

import app.routers.me as me_router
from app.models import Season, SeasonReservation, ServiceBooking, ServiceItem, Submission, User
from app.services.users import delete_account, update_profile
from tests.conftest import approve, login, submit


def _png(color=(200, 0, 0)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(out, format="PNG")
    return out.getvalue()


def _uid(client, h) -> int:
    return client.get("/api/v1/me", headers=h).json()["id"]


# ---------- 1. PATCH /me avatar_url ----------


def test_patch_avatar_url_only_clears_or_keeps(client, tmp_path, monkeypatch):
    monkeypatch.setattr(me_router, "UPLOADS_DIR", tmp_path)
    other = login(client, "avatar_other_user")
    other_url = client.post("/api/v1/me/avatar", files={"file": ("o.png", _png((1, 2, 3)), "image/png")},
                            headers=other).json()["avatar_url"]
    h = login(client, "avatar_patcher")
    for bad in ("https://tracker.example.net/pixel.gif?uid=1", "javascript:alert(1)", other_url):
        r = client.patch("/api/v1/me", json={"avatar_url": bad}, headers=h)
        assert r.status_code == 400, (bad, r.text)
        assert r.json()["detail"] == "请通过上传更换头像"
    assert client.get("/api/v1/me", headers=h).json()["avatar_url"] is None

    url = client.post("/api/v1/me/avatar", files={"file": ("a.png", _png(), "image/png")},
                      headers=h).json()["avatar_url"]
    # the profile page re-sends the URL the upload returned: a no-op
    r = client.patch("/api/v1/me", json={"nickname": "桂香", "avatar_url": url}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["avatar_url"] == url and r.json()["nickname"] == "桂香"
    assert client.patch("/api/v1/me", json={"avatar_url": "https://evil.test/a.jpg"},
                        headers=h).status_code == 400
    assert client.get("/api/v1/me", headers=h).json()["avatar_url"] == url
    # clearing still works, with null or ""
    assert client.patch("/api/v1/me", json={"avatar_url": ""}, headers=h).json()["avatar_url"] is None
    client.post("/api/v1/me/avatar", files={"file": ("a.png", _png(), "image/png")}, headers=h)
    assert client.patch("/api/v1/me", json={"avatar_url": None}, headers=h).json()["avatar_url"] is None


# ---------- 2. a deleted author's works ----------


def test_deleted_author_work_is_gone_and_channel_identity_scrubbed(client, db):
    h = login(client, "leaver_work")
    r = client.post("/api/v1/submissions", json={
        "event_id": 1, "title": "二胡独奏", "description": "我是西湖区某某社区的张桂香",
        "submit_mode": "platform_find", "finder_nickname": "张桂香的二胡",
    }, headers=h)
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    approve(client, sid, finder_user_name="v2_060000231003b20faf9ac5e88c1bc", feed_id="export/xyz",
            video_url="https://weixin.qq.com/sph/Leaver1")
    assert client.get(f"/api/v1/submissions/{sid}").status_code == 200
    assert client.delete("/api/v1/me", headers=h).status_code == 200

    viewer = login(client, "viewer_after_delete")
    for headers in (None, viewer):
        r = client.get(f"/api/v1/submissions/{sid}", headers=headers)
        assert r.status_code == 404, r.text
    for path in ("/api/v1/works/feed", "/api/v1/works/feed?order=popular", "/api/v1/rankings",
                 "/api/v1/rankings?event_id=1"):
        body = client.get(path).json()
        assert sid not in {w.get("id", w.get("submission_id")) for w in body}, path
    items = client.get("/api/v1/events/1/submissions").json()["items"]
    assert sid not in {w["id"] for w in items}
    assert client.post(f"/api/v1/submissions/{sid}/like", headers=viewer).status_code == 400

    db.expire_all()
    sub = db.get(Submission, sid)
    assert sub.finder_nickname is None and sub.finder_user_name is None and sub.feed_token is None
    assert sub.description == ""


# ---------- 3. avatar files on deletion ----------


def test_delete_account_removes_own_avatar_files_only(client, tmp_path, monkeypatch):
    monkeypatch.setattr(me_router, "UPLOADS_DIR", tmp_path)
    h = login(client, "avatar_leaver")
    uid = _uid(client, h)
    url = client.post("/api/v1/me/avatar", files={"file": ("a.png", _png(), "image/png")},
                      headers=h).json()["avatar_url"]
    folder = tmp_path / "avatars"
    assert (folder / url.rsplit("/", 1)[-1]).exists()
    (folder / f"{uid}-legacy.gif").write_bytes(b"old")
    neighbour = folder / f"{uid}0-someone-else.jpg"  # user {uid}0 shares the digits, not the prefix
    neighbour.write_bytes(b"keep")
    assert client.delete("/api/v1/me", headers=h).status_code == 200
    assert sorted(p.name for p in folder.iterdir()) == [neighbour.name]


def test_delete_account_survives_avatar_unlink_errors(client, tmp_path, monkeypatch):
    monkeypatch.setattr(me_router, "UPLOADS_DIR", tmp_path)
    h = login(client, "avatar_leaver_err")
    client.post("/api/v1/me/avatar", files={"file": ("a.png", _png(), "image/png")}, headers=h)

    def boom(self, missing_ok=False):
        raise PermissionError("read-only")

    monkeypatch.setattr(me_router.Path, "unlink", boom)
    assert client.delete("/api/v1/me", headers=h).status_code == 200
    assert client.get("/api/v1/me", headers=h).status_code == 401


# ---------- 4. profile / avatar writes racing deletion ----------


def test_profile_write_racing_deletion_is_refused(client, session_factory):
    h = login(client, "racer")
    uid = _uid(client, h)
    s1 = session_factory()
    stale = s1.get(User, uid)  # what get_current_user handed the PATCH handler
    s1.commit()
    with session_factory() as s2:
        delete_account(s2, uid)  # DELETE /me commits in between
    with pytest.raises(Exception) as exc:
        update_profile(s1, stale, {"nickname": "王秀英", "city": "杭州", "community": "西湖社区3栋"})
    assert getattr(exc.value, "status_code", None) == 401
    s1.close()
    with session_factory() as s3:
        u = s3.get(User, uid)
        assert u.deleted_at is not None
        assert u.nickname == "已注销用户" and u.city == "" and u.community == ""


def test_avatar_upload_racing_deletion_is_refused(client, tmp_path, monkeypatch, session_factory):
    monkeypatch.setattr(me_router, "UPLOADS_DIR", tmp_path)
    h = login(client, "racer2")
    uid = _uid(client, h)
    real = me_router._encode_avatar

    def encode_then_delete(raw):
        out = real(raw)
        with session_factory() as s2:
            delete_account(s2, uid)  # DELETE /me lands while the upload is re-encoding
        return out

    monkeypatch.setattr(me_router, "_encode_avatar", encode_then_delete)
    r = client.post("/api/v1/me/avatar", files={"file": ("a.png", _png(), "image/png")}, headers=h)
    assert r.status_code == 401 and r.json()["detail"] == "请先登录"
    with session_factory() as s3:
        u = s3.get(User, uid)
        assert u.deleted_at is not None and u.avatar_url is None
    folder = tmp_path / "avatars"
    assert not folder.exists() or not [p for p in folder.iterdir() if p.name.startswith(f"{uid}-")]


# ---------- 5. nickname / district / community validation ----------


@pytest.mark.parametrize("nick", ["​", "ㅤ", "ᅟᅠ", "ﾠ ", " 　 ", "\t"])
def test_nickname_blank_after_invisible_fillers(client, nick):
    h = login(client, "nick_blank")
    r = client.patch("/api/v1/me", json={"nickname": nick}, headers=h)
    assert r.status_code == 400, (nick, r.text)
    assert r.json()["detail"] in ("昵称不能为空", "昵称含有不支持的字符")
    if nick.strip() and not any(c in nick for c in "​\t"):
        assert r.json()["detail"] == "昵称不能为空"


@pytest.mark.parametrize("nick", ["‮LOOF", "a\nb", "a\x07b", "桂​香", "桂 香", "桂 香",
                                  "桂香", "桂⁦香", "﻿桂香"])
def test_nickname_rejects_control_and_format_chars(client, nick):
    h = login(client, "nick_ctrl")
    r = client.patch("/api/v1/me", json={"nickname": nick}, headers=h)
    assert r.status_code == 400, (nick, r.text)
    assert r.json()["detail"] == "昵称含有不支持的字符"


@pytest.mark.parametrize("nick", ["已注销用户", " 已注销用户 ", "龄花里官方", "客服小王", "官 方号"])
def test_nickname_rejects_reserved_names(client, nick):
    h = login(client, "nick_reserved")
    r = client.patch("/api/v1/me", json={"nickname": nick}, headers=h)
    assert r.status_code == 400, (nick, r.text)
    assert r.json()["detail"] == "这个昵称不能使用，请换一个"


def test_nickname_still_accepts_ordinary_names(client):
    h = login(client, "nick_ok")
    for nick in ("桂香阿姨", "王 秀英", "Rose 玫瑰", "开心🌸", "\U0001F469‍\U0001F33e 农家乐", "已注销"):
        r = client.patch("/api/v1/me", json={"nickname": nick}, headers=h)
        assert r.status_code == 200, (nick, r.text)
        assert r.json()["nickname"] == nick


@pytest.mark.parametrize("field,label", [("community", "社区"), ("district", "区县")])
@pytest.mark.parametrize("value", ["\x00\x1b[31m", "西湖​", "‮区"])
def test_district_and_community_reject_control_and_format_chars(client, field, label, value):
    h = login(client, "region_ctrl")
    r = client.patch("/api/v1/me", json={field: value}, headers=h)
    assert r.status_code == 400, (field, value, r.text)
    assert r.json()["detail"] == f"{label}含有不支持的字符"
    assert client.patch("/api/v1/me", json={field: "西湖 幸福里"}, headers=h).status_code == 200


# ---------- 6. bookings and reservations on deletion ----------


def test_delete_account_frees_service_capacity_and_reservations(client, db):
    from datetime import timedelta

    from app.rules import china_day

    h = login(client, "booker_leaver")
    uid = _uid(client, h)
    other = login(client, "booker_stays")
    other_id = _uid(client, other)
    item = ServiceItem(kind="retreat", title="游学", content={}, active=True)
    db.add(item)
    today = china_day()
    season = Season(title="未来赛期", starts_on=today + timedelta(days=30), ends_on=today + timedelta(days=60),
                    publication="published")
    db.add(season)
    db.flush()
    db.add_all([ServiceBooking(item_id=item.id, user_id=uid, party_size=3),
                ServiceBooking(item_id=item.id, user_id=other_id, party_size=1),
                SeasonReservation(season_id=season.id, user_id=uid),
                SeasonReservation(season_id=season.id, user_id=other_id)])
    db.commit()

    assert client.delete("/api/v1/me", headers=h).status_code == 200
    db.expire_all()
    from sqlalchemy import select

    assert db.scalars(select(ServiceBooking.user_id).where(ServiceBooking.item_id == item.id)).all() == [other_id]
    assert db.scalars(select(SeasonReservation.user_id)
                      .where(SeasonReservation.season_id == season.id)).all() == [other_id]


def test_delete_account_refused_keeps_bookings(client, db):
    """A refused deletion (open order) changes nothing."""
    from tests.test_shop import ADDRESS, _product, _rich_user

    h = _rich_user(client, db, "booker_refused")
    uid = _uid(client, h)
    belt = _product(client, "艾草暖腰带")
    assert client.post("/api/v1/orders", json={"product_id": belt["id"], "address": ADDRESS},
                       headers=h).status_code == 200
    item = ServiceItem(kind="retreat", title="游学2", content={}, active=True)
    db.add(item)
    db.flush()
    db.add(ServiceBooking(item_id=item.id, user_id=uid, party_size=2))
    db.commit()
    sid = submit(client, h).json()["id"]
    approve(client, sid, finder_user_name="v2_keep")
    assert client.delete("/api/v1/me", headers=h).status_code == 400
    db.expire_all()
    assert db.get(ServiceBooking, (item.id, uid)) is not None
    assert db.get(Submission, sid).finder_user_name == "v2_keep"
