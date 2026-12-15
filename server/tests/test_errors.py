"""Values the database refuses (out-of-range integers, NUL bytes, over-long strings) are a 400,
not a 500. PostgreSQL refuses all three; SQLite stores most of them, so the request-level cases
check only that nothing fails."""

import pytest
from sqlalchemy.exc import DataError

from app.main import app
from tests.conftest import ADMIN, TEST_DATABASE_URL, login

ON_PG = not TEST_DATABASE_URL.startswith("sqlite")
TOO_BIG = 2**63


@pytest.fixture()
def data_error_route():
    path = "/api/v1/__test__/data-error"

    def boom():
        raise DataError("INSERT ...", {}, Exception("integer out of range"))

    app.add_api_route(path, boom, methods=["GET"])
    yield path
    app.router.routes = [r for r in app.router.routes if getattr(r, "path", None) != path]


def test_database_data_error_is_a_400(client, data_error_route):
    r = client.get(data_error_route)
    assert r.status_code == 400
    assert r.json() == {"detail": "请求参数有误"}


@pytest.mark.skipif(not ON_PG, reason="SQLite's driver raises OverflowError before the query is sent")
def test_out_of_range_ids_are_not_a_500(client):
    me = login(client)
    for method, path, body in [
        ("POST", f"/api/v1/orders/{TOO_BIG}/cancel", None),
        ("POST", f"/api/v1/events/{TOO_BIG}/enroll", None),
        ("PUT", f"/api/v1/seasons/{TOO_BIG}/reservation", None),
        ("POST", "/api/v1/orders/quote", {"product_id": TOO_BIG, "use_flowers": True}),
        ("POST", "/api/v1/submissions", {"event_id": TOO_BIG, "title": "t", "video_url": "https://weixin.qq.com/sph/x1"}),
    ]:
        r = client.request(method, path, json=body, headers=me)
        assert r.status_code in (400, 404), (path, r.status_code, r.text)
    r = client.post(f"/api/v1/admin/users/{TOO_BIG}/freeze", json={"reason": "x"}, headers=ADMIN)
    assert r.status_code in (400, 404), r.text


def test_nul_bytes_are_not_a_500(client):
    me = login(client)
    r = client.patch("/api/v1/me", json={"nickname": "桂\x00香"}, headers=me)
    assert r.status_code == 400, r.text  # control characters are refused in nicknames
    r = client.patch("/api/v1/me", json={"city": "杭\x00州"}, headers=me)
    assert r.status_code == (400 if ON_PG else 200), r.text
    # the request after a refused one works normally
    r = client.patch("/api/v1/me", json={"nickname": "桂香"}, headers=me)
    assert r.status_code == 200 and r.json()["nickname"] == "桂香"


def test_over_long_dev_openid_is_not_a_500(client):
    r = client.post("/api/v1/auth/login", json={"code": "x", "dev_openid": "x" * 200})
    assert r.status_code in (200, 400), r.text
    if ON_PG:
        assert r.status_code == 400
