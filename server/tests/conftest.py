import os

os.environ.update(
    DATABASE_URL="sqlite://",
    WECHAT_MOCK_LOGIN="true",
    WECHAT_PAY_MODE="mock",
    # A developer's .env may carry merchant config; off-mode tests expect none.
    **{k: "" for k in (
        "WECHAT_APPID", "WECHAT_PAY_MCHID", "WECHAT_PAY_APIV3_KEY", "WECHAT_PAY_CERT_SERIAL",
        "WECHAT_PAY_PRIVATE_KEY_PATH", "WECHAT_PAY_PUBLIC_KEY_ID", "WECHAT_PAY_PUBLIC_KEY_PATH",
        "WECHAT_PAY_NOTIFY_BASE",
    )},
    JWT_SECRET="test-secret-0123456789abcdef0123456789abcdef",
    ASSET_BASE_URL="http://assets.test/static/assets/",
    UPLOAD_BASE_URL="http://assets.test/static/uploads/",
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.config import get_settings  # noqa: E402

get_settings.cache_clear()

from app.db import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed  # noqa: E402
from app.security import create_admin_token  # noqa: E402
from app.services.admin_accounts import create_account  # noqa: E402

ADMIN_USERNAME = "ops"
ADMIN_PASSWORD = "test-pass-123"
# The fixture DB always creates this account first (id 1, token_version 0).
ADMIN = {"Authorization": f"Bearer {create_admin_token(1, 0)}"}
GOOD_LINK = "https://weixin.qq.com/sph/AbCdEf123"


# Default: in-memory SQLite. Set TEST_DATABASE_URL (a throwaway Postgres DB!)
# to run the same suite against PostgreSQL; its tables are dropped per test.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "sqlite://")


@pytest.fixture()
def session_factory():
    if TEST_DATABASE_URL.startswith("sqlite"):
        engine = create_engine(
            TEST_DATABASE_URL, connect_args={"check_same_thread": False}, poolclass=StaticPool
        )

        @event.listens_for(engine, "connect")
        def _fk(dbapi_conn, _):
            dbapi_conn.execute("PRAGMA foreign_keys=ON")
    else:
        engine = create_engine(TEST_DATABASE_URL)
        Base.metadata.drop_all(engine)

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        seed(db)
        # General transaction tests exercise submissions and votes in open competitions.
        from datetime import timedelta
        from app.models import Season
        from app.rules import china_day
        for period in db.query(Season):
            period.starts_on=china_day()-timedelta(days=1)
            period.ends_on=china_day()+timedelta(days=2)
        create_account(db, ADMIN_USERNAME, ADMIN_PASSWORD, "运营")
        db.commit()
    yield factory
    engine.dispose()


@pytest.fixture()
def db(session_factory):
    with session_factory() as s:
        yield s


@pytest.fixture()
def client(session_factory):
    def _get_db():
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def cash_quote(client, headers, product_id, use_flowers=True):
    response = client.post("/api/v1/orders/quote", headers=headers,
                           json={"product_id": product_id, "use_flowers": use_flowers})
    assert response.status_code == 200, response.text
    return response.json()


def login(client, openid: str = "user_a") -> dict:
    r = client.post("/api/v1/auth/login", json={"code": "x", "dev_openid": openid})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


_link_seq = iter(range(1, 1_000_000))


def submit(client, headers, event_id: int = 1, url: str | None = None, title: str = "我的作品"):
    """A fresh video link per call unless `url` is given: one video can back
    only one live submission."""
    if url is None:
        url = f"{GOOD_LINK}{next(_link_seq)}"
    return client.post(
        "/api/v1/submissions",
        json={"event_id": event_id, "title": title, "video_url": url},
        headers=headers,
    )


def approve(client, submission_id: int, **extra):
    """Approving requires a feed_token; default to one unique to the submission."""
    extra.setdefault("feed_token", f"tok-auto-{submission_id}")
    r = client.post(
        f"/api/v1/admin/submissions/{submission_id}/review",
        json={"action": "approve", **extra},
        headers=ADMIN,
    )
    assert r.status_code == 200, r.text
    return r.json()


def balance(client, headers) -> int:
    return client.get("/api/v1/me", headers=headers).json()["flower_balance"]


def fund(client, headers, n: int) -> None:
    """Give the logged-in user `n` flowers via the admin adjust endpoint
    (new users start at 0)."""
    uid = client.get("/api/v1/me", headers=headers).json()["id"]
    r = client.post(
        f"/api/v1/admin/users/{uid}/flowers", json={"delta": n, "note": "test fund"}, headers=ADMIN
    )
    assert r.status_code == 200, r.text
