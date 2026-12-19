from app.rules import level_info
from tests.conftest import login


def test_health(client):
    assert client.get("/api/v1/health").json() == {"ok": True}


def test_mock_login_creates_user_with_zero_balance(client):
    r = client.post("/api/v1/auth/login", json={"code": "anything"})
    assert r.status_code == 200
    body = r.json()
    assert body["token"]
    user = body["user"]
    assert user["flower_balance"] == 0
    assert user["growth_value"] == 0
    assert user["received_like_count"] == 0
    assert user["level_name"] == "银龄新人"
    assert user["next_level_name"] == "社区新星"
    assert user["next_level_value"] == 300
    assert user["nickname"] == "银龄生活家"
    assert user["city"] == ""  # unset until the user picks one; no fake default city
    assert user["enrolled_count"] == 0 and user["submission_count"] == 0
    assert set(user) == {
        "id", "nickname", "avatar_url", "city", "district", "community", "flower_balance",
        "growth_value", "level_name", "next_level_name", "next_level_value",
        "enrolled_count", "submission_count", "received_like_count", "flower_debt", "frozen", "invite_code", "created_at", "share_source",
    }

    # second login: same user
    again = client.post("/api/v1/auth/login", json={"code": "other"}).json()
    assert again["user"]["id"] == user["id"]
    assert again["user"]["flower_balance"] == 0
    h = {"Authorization": f"Bearer {again['token']}"}
    ledger = client.get("/api/v1/flowers/ledger", headers=h).json()
    assert ledger["total"] == 0 and ledger["items"] == []


def test_dev_openid_gives_distinct_users(client):
    a = client.post("/api/v1/auth/login", json={"code": "x", "dev_openid": "a"}).json()["user"]
    b = client.post("/api/v1/auth/login", json={"code": "x", "dev_openid": "b"}).json()["user"]
    assert a["id"] != b["id"]


def test_me_requires_auth(client):
    r = client.get("/api/v1/me")
    assert r.status_code == 401
    assert r.json() == {"detail": "请先登录"}
    assert client.get("/api/v1/me", headers={"Authorization": "Bearer junk"}).status_code == 401


def test_me_get_and_patch(client):
    h = login(client)
    me = client.get("/api/v1/me", headers=h).json()
    assert me["flower_balance"] == 0
    r = client.patch("/api/v1/me", json={"nickname": " 桂香阿姨 ", "city": "苏州", "community": "幸福里"}, headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["nickname"] == "桂香阿姨"
    assert body["city"] == "苏州"
    assert body["community"] == "幸福里"
    assert body["district"] == ""
    # the region picker says 杭州市; free text may say 杭州 — both store 杭州
    assert client.patch("/api/v1/me", json={"city": "杭州市", "district": "西湖区"}, headers=h).json()["city"] == "杭州"
    assert client.patch("/api/v1/me", json={"city": "北京市"}, headers=h).json()["city"] == "北京"
    r = client.patch("/api/v1/me", json={"nickname": "  "}, headers=h)
    assert r.status_code == 400
    assert r.json()["detail"] == "昵称不能为空"


def _png(size=(64, 48), color=(200, 30, 30, 255), mode="RGBA") -> bytes:
    from io import BytesIO

    from PIL import Image

    out = BytesIO()
    Image.new(mode, size, color).save(out, format="PNG")
    return out.getvalue()


def _avatar_file(tmp_path, url: str):
    return tmp_path / "avatars" / url.rsplit("/", 1)[-1]


def test_avatar_upload(client, tmp_path, monkeypatch):
    from io import BytesIO

    from PIL import Image

    import app.routers.me as me_router

    monkeypatch.setattr(me_router, "UPLOADS_DIR", tmp_path)
    h = login(client)
    # transparent PNG: re-encoded as JPEG, transparency flattened onto white
    r = client.post("/api/v1/me/avatar", files={"file": ("a.png", _png(color=(0, 0, 0, 0)), "image/png")}, headers=h)
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"avatar_url"}
    url = r.json()["avatar_url"]
    assert url.startswith("http://assets.test/static/uploads/avatars/") and url.endswith(".jpg")
    assert client.get("/api/v1/me", headers=h).json()["avatar_url"] == url
    with Image.open(_avatar_file(tmp_path, url)) as img:
        assert img.format == "JPEG" and img.size == (64, 48)
        assert all(c >= 250 for c in img.convert("RGB").getpixel((10, 10)))
    bad = client.post("/api/v1/me/avatar", files={"file": ("a.txt", b"hello", "text/plain")}, headers=h)
    assert bad.status_code == 400
    # right magic bytes, not an image
    fake = b"GIF89a" + b"<html><script>alert(1)</script></html>" + b"A" * 1000
    assert client.post("/api/v1/me/avatar", files={"file": ("x.gif", fake, "image/gif")}, headers=h).status_code == 400
    big = client.post(
        "/api/v1/me/avatar", files={"file": ("b.png", _png() + b"0" * (2 * 1024 * 1024), "image/png")}, headers=h
    )
    assert big.status_code == 400
    assert client.get("/api/v1/me", headers=h).json()["avatar_url"] == url  # failures keep the avatar
    # a GIF (first frame) and a WebP are accepted too
    for fmt in ("GIF", "WEBP"):
        out = BytesIO()
        Image.new("RGB", (30, 30), (0, 120, 0)).save(out, format=fmt)
        r = client.post("/api/v1/me/avatar", files={"file": ("a", out.getvalue(), "image/*")}, headers=h)
        assert r.status_code == 200, (fmt, r.text)


def test_avatar_downscaled_exif_stripped_orientation_applied(client, tmp_path, monkeypatch):
    from io import BytesIO

    from PIL import Image

    import app.routers.me as me_router

    monkeypatch.setattr(me_router, "UPLOADS_DIR", tmp_path)
    h = login(client)
    img = Image.new("RGB", (1600, 800), (10, 20, 200))
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: rotate 90 CW to display -> 800 x 1600
    exif[0x8825] = {1: "N", 2: (31.0, 18.0, 0.0), 3: "E", 4: (120.0, 37.0, 0.0)}  # GPS
    out = BytesIO()
    img.save(out, format="JPEG", exif=exif)
    r = client.post("/api/v1/me/avatar", files={"file": ("p.jpg", out.getvalue(), "image/jpeg")}, headers=h)
    assert r.status_code == 200, r.text
    with Image.open(_avatar_file(tmp_path, r.json()["avatar_url"])) as saved:
        assert saved.format == "JPEG"
        assert saved.size == (256, 512)
        assert not saved.getexif() and "exif" not in saved.info


def test_avatar_rejects_pixel_bombs(client, tmp_path, monkeypatch):
    import app.routers.me as me_router

    monkeypatch.setattr(me_router, "UPLOADS_DIR", tmp_path)
    h = login(client)
    bomb = _png(size=(8000, 5000), color=0, mode="L")  # 40 M pixels, a few KB
    assert len(bomb) < 2 * 1024 * 1024
    r = client.post("/api/v1/me/avatar", files={"file": ("b.png", bomb, "image/png")}, headers=h)
    assert r.status_code == 400
    assert not (tmp_path / "avatars").exists() or not list((tmp_path / "avatars").iterdir())


def test_avatar_files_bounded_per_user(client, tmp_path, monkeypatch):
    """Each user keeps at most the new avatar and the one it replaced;
    re-uploading the same picture reuses its file; other users' files stay."""
    import app.routers.me as me_router

    monkeypatch.setattr(me_router, "UPLOADS_DIR", tmp_path)
    other = login(client, "avatar_other")
    other_url = client.post(
        "/api/v1/me/avatar", files={"file": ("o.png", _png(color=(1, 2, 3, 255)), "image/png")}, headers=other
    ).json()["avatar_url"]
    h = login(client, "avatar_owner")
    uid = client.get("/api/v1/me", headers=h).json()["id"]
    (tmp_path / "avatars" / f"{uid}-legacy.gif").write_bytes(b"GIF89a old upload")  # from the old naming
    urls = []
    for i in range(6):
        r = client.post(
            "/api/v1/me/avatar", files={"file": ("a.png", _png(color=(i * 40, 0, 0, 255)), "image/png")}, headers=h
        )
        assert r.status_code == 200, r.text
        urls.append(r.json()["avatar_url"])
    assert len(set(urls)) == 6
    mine = sorted(f.name for f in (tmp_path / "avatars").iterdir() if f.name.startswith(f"{uid}-"))
    assert mine == sorted(_avatar_file(tmp_path, u).name for u in urls[-2:])
    assert _avatar_file(tmp_path, other_url).exists()
    # same picture again: same name, nothing new on disk
    again = client.post(
        "/api/v1/me/avatar", files={"file": ("a.png", _png(color=(200, 0, 0, 255)), "image/png")}, headers=h
    ).json()["avatar_url"]
    assert again == urls[-1]
    assert client.get("/api/v1/me", headers=h).json()["avatar_url"] == again
    assert _avatar_file(tmp_path, again).exists()


def test_levels():
    assert level_info(0) == ("银龄新人", "社区新星", 300)
    assert level_info(299) == ("银龄新人", "社区新星", 300)
    assert level_info(300) == ("社区新星", "银龄新星", 1000)
    assert level_info(1000) == ("银龄新星", "龄花达人", 3000)
    assert level_info(3000) == ("龄花达人", "龄花名家", 8000)
    assert level_info(9000) == ("龄花名家", None, None)


def test_validation_errors_are_400_with_chinese_detail(client):
    r = client.post("/api/v1/auth/login", json=[])
    assert r.status_code == 400
    assert isinstance(r.json()["detail"], str)
