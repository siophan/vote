import json
from io import BytesIO

import pytest
from PIL import Image

from tests.conftest import ADMIN, GOOD_LINK, approve, login, submit

API = "/api/v1"
UPLOAD = API + "/submissions/with-cover"
DATA = dict(event_id=1, title="幸福一家人", video_url=GOOD_LINK)


@pytest.fixture
def covers(tmp_path, monkeypatch):
    for module in ("services.submissions", "routers.me", "routers.admin_shop"):
        monkeypatch.setattr("app." + module + ".UPLOADS_DIR", tmp_path)
    return tmp_path / "submissions"


def photo():
    buf = BytesIO()
    Image.new("RGB", (1800, 900), "#428083").save(buf, "JPEG", exif=b"Exif\0\0test")
    return {"file": ("album.jpg", buf.getvalue(), "image/jpeg")}


def send(client, headers, data=DATA, files=None):
    return client.post(UPLOAD, headers=headers, files=files or photo(),
                       data={"data": json.dumps(data, ensure_ascii=False)})


@pytest.mark.parametrize("mode", ["link", "platform_find"])
def test_cover_review_and_feed(client, covers, mode):
    h = login(client)
    data = DATA if mode == "link" else dict(event_id=1, title="家宴", submit_mode=mode, finder_nickname="小明")
    r = send(client, h, data)
    assert r.status_code == 200, r.text
    w = r.json()
    path, = covers.iterdir()
    with Image.open(path) as img:
        assert img.format == "WEBP" and img.size == (1600, 800) and not img.getexif()
    url = f"{API}/submissions/{w['id']}/cover/{path.name}"
    # The author sees a signed link before approval; a tampered or expired one is refused.
    signed = w["cover_url"].removeprefix("http://assets.test")
    assert signed.startswith(url + "?exp=") and client.get(signed).content == path.read_bytes()
    assert client.get(signed[:-1] + ("0" if signed[-1] != "0" else "1")).status_code == 404
    assert client.get(url + "?exp=1&sig=" + signed.rsplit("sig=", 1)[1]).status_code == 404
    mine, = client.get(API + "/me/submissions", headers=h).json()
    assert client.get(mine["cover_url"].removeprefix("http://assets.test")).status_code == 200
    preview = f"{API}/admin/work-desk/{w['id']}/cover"
    assert client.get(url).status_code == 404
    assert client.get(preview).status_code == 401
    assert client.get(preview, headers=h).status_code in (401, 403)
    assert client.get(preview, headers=ADMIN).content == path.read_bytes()
    assert w["title"] == data["title"]
    detail = client.get(f"{API}/admin/work-desk/{w['id']}", headers=ADMIN).json()
    assert detail["member_cover"] and "sig=" in detail["cover"]
    assert detail["cover_ref"] == "upload:submissions/" + path.name
    assert not client.get(API + "/works/feed").json()
    approve(client, w["id"])
    item, = client.get(API + "/works/feed").json()
    assert item["cover_url"] == item["cover"] == "http://assets.test" + url
    assert client.get(f"{API}/submissions/{w['id']}").json()["cover_url"] == item["cover_url"]
    image = client.get(url)
    assert image.content == path.read_bytes() and "no-store" in image.headers["cache-control"]
    assert client.get(url + "2").status_code == 404
    for rev, action in enumerate(["hide", "show", "recycle"], 1):
        result = client.post(API + "/admin/works/batch", headers=ADMIN,
                             json=dict(action=action, items=[dict(id=w["id"], revision=rev)]))
        assert result.is_success, result.text
        assert client.get(url).status_code == (200 if action == "show" else 404)


def test_preview_roles_and_withdrawal(client, covers):
    w = send(client, login(client)).json()
    preview = f"{API}/admin/work-desk/{w['id']}/cover"
    for role, expected in (("support", 403), ("reviewer", 200), ("editor", 200)):
        login_data = dict(username="cover-" + role, password="test-password-123")
        assert client.post(API + "/admin/accounts", headers=ADMIN, json=login_data | {"role": role}).is_success
        session = client.post(API + "/admin/auth/login", json=login_data).json()
        headers = {"Authorization": "Bearer " + session["token"]}
        assert client.get(preview, headers=headers).status_code == expected
    approve(client, w["id"])
    url = client.get(API + "/works/feed").json()[0]["cover_url"]
    assert client.get(url).status_code == 200
    result = client.post(f"{API}/admin/submissions/{w['id']}/review", headers=ADMIN,
                         json={"action": "reject", "reason": "撤回"})
    assert result.is_success
    assert client.get(url).status_code == 404
    assert client.get(preview, headers=ADMIN).status_code == 200


def test_static_member_cover_blocked(covers, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.main import PublicStaticFiles

    monkeypatch.setattr("app.main.UPLOADS_DIR", covers.parent)
    covers.mkdir()
    member = "1-" + "a" * 32 + ".webp"
    operator = "a" * 64 + ".webp"
    for name in (member, operator):
        (covers / name).write_bytes(b"cover")
    app = FastAPI()
    app.mount("/", PublicStaticFiles(directory=covers.parent, follow_symlink=True))
    static = TestClient(app)
    response = static.get("/submissions/" + operator)
    assert response.content == b"cover"
    assert static.get("/submissions/" + member).status_code == 404


def test_platform_retry_with_or_without_cover(client, covers):
    h = login(client)
    data = dict(event_id=1, title=" 家宴 ", submit_mode="platform_find", finder_nickname=" 小明 ")
    first = send(client, h, data).json()
    assert send(client, h, data).status_code == 400
    assert client.post(API + "/submissions", headers=h, json=data).status_code == 400
    assert len(list(covers.iterdir())) == 1
    assert client.post(API + "/submissions", headers=h, json=data | {"title": "家宴二"}).is_success
    result = client.post(f"{API}/admin/submissions/{first['id']}/review", headers=ADMIN,
                         json={"action": "reject", "reason": "重新提交"})
    assert result.is_success
    assert send(client, h, data).is_success


def test_invalid_cover_and_duplicate_do_not_leave_files(client, covers):
    h = login(client)
    assert send(client, {}).status_code == 401
    assert send(client, h, {"event_id": 1}).status_code == 400
    assert send(client, h, files={"file": ("bad.jpg", b"not an image")}).status_code == 400
    assert send(client, h, files={"file": ("big.jpg", b"x" * (8 * 1024**2 + 1))}).status_code == 400
    assert client.get(API + "/me", headers=h).json()["enrolled_count"] == 0
    assert submit(client, h, url=GOOD_LINK).json()["cover_url"] is None
    assert send(client, h).status_code == 400
    assert not list(covers.glob("*"))


def test_operator_replacement_and_user_cleanup(client, covers):
    h = login(client)
    work = send(client, h).json()
    other = send(client, login(client, "other"), DATA | {"video_url": GOOD_LINK + "B"}).json()
    other_ref = client.get(f"{API}/admin/work-desk/{other['id']}", headers=ADMIN).json()["cover_ref"]
    assert client.post(f"{API}/admin/submissions/{work['id']}/review", headers=ADMIN,
                       json={"action": "approve", "feed_token": "test", "cover_url": other_ref}).status_code == 400
    ref = client.post(API + "/admin/media/submissions", files=photo(), headers=ADMIN).json()["image"]
    approve(client, work["id"], cover_url=ref)
    assert client.get(API + "/works/feed").json()[0]["cover_url"].endswith(ref[7:])
    assert client.delete(API + "/me", headers=h).is_success
    assert {f.name for f in covers.iterdir()} == {
        ref.rsplit("/", 1)[1], other_ref.rsplit("/", 1)[1]
    }


def test_commit_failure_removes_cover(client, covers, monkeypatch):
    h = login(client)

    def abort_commit(db):
        assert len(list(covers.glob("*.webp"))) == 1
        raise RuntimeError("test rollback")

    monkeypatch.setattr("sqlalchemy.orm.Session.commit", abort_commit)
    with pytest.raises(RuntimeError, match="test rollback"):
        send(client, h)
    assert not list(covers.glob("*"))
