from app.security import create_token
from app.services.admin_accounts import LOCKED, LOGIN_FAILED, MAX_FAILED_LOGINS
from tests.conftest import ADMIN, ADMIN_PASSWORD, ADMIN_USERNAME, login

API = "/api/v1/admin"


def admin_login(client, username=ADMIN_USERNAME, password=ADMIN_PASSWORD):
    return client.post(f"{API}/auth/login", json={"username": username, "password": password})


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def new_account(client, username="xiaowang", password="xiaowang-pass", display_name="小王"):
    r = client.post(f"{API}/accounts", json={"username": username, "password": password, "display_name": display_name},
                    headers=ADMIN)
    assert r.status_code == 201, r.text
    return r.json()


def test_login_returns_working_token(client):
    r = admin_login(client)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["account"]["username"] == ADMIN_USERNAME
    assert body["account"]["last_login_at"] is not None
    h = bearer(body["token"])
    assert client.get(f"{API}/stats", headers=h).status_code == 200
    assert client.get(f"{API}/me", headers=h).json()["display_name"] == "运营"


def test_username_is_case_insensitive(client):
    assert admin_login(client, username="  OPS ").status_code == 200


def test_wrong_password_and_unknown_user_look_the_same(client):
    wrong = admin_login(client, password="nope-nope")
    unknown = admin_login(client, username="ghost", password="nope-nope")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["detail"] == unknown.json()["detail"] == LOGIN_FAILED


def test_lockout_after_repeated_failures(client):
    for _ in range(MAX_FAILED_LOGINS - 1):
        assert admin_login(client, password="nope-nope").json()["detail"] == LOGIN_FAILED
    assert admin_login(client, password="nope-nope").json()["detail"] == LOCKED
    # even the right password is refused while locked
    r = admin_login(client)
    assert r.status_code == 401 and r.json()["detail"] == LOCKED
    accounts = client.get(f"{API}/accounts", headers=ADMIN).json()
    assert accounts[0]["locked"] is True


def test_success_resets_failure_counter(client):
    for _ in range(MAX_FAILED_LOGINS - 1):
        admin_login(client, password="nope-nope")
    assert admin_login(client).status_code == 200
    for _ in range(MAX_FAILED_LOGINS - 1):
        assert admin_login(client, password="nope-nope").json()["detail"] == LOGIN_FAILED


def test_user_token_and_admin_token_are_not_interchangeable(client):
    token = admin_login(client).json()["token"]
    assert client.get("/api/v1/me", headers=bearer(token)).status_code == 401
    assert client.get(f"{API}/me", headers=login(client)).status_code == 401
    assert client.get(f"{API}/me", headers=bearer(create_token(1))).status_code == 401


def test_create_and_list_accounts(client):
    acc = new_account(client)
    assert acc["username"] == "xiaowang" and acc["display_name"] == "小王" and acc["is_active"]
    names = [a["username"] for a in client.get(f"{API}/accounts", headers=ADMIN).json()]
    assert names == [ADMIN_USERNAME, "xiaowang"]
    # a new account has full access
    h = bearer(admin_login(client, "xiaowang", "xiaowang-pass").json()["token"])
    assert client.post(f"{API}/accounts", json={"username": "laoli", "password": "laoli-pass"}, headers=h).status_code == 201
    assert client.get(f"{API}/accounts", headers=h).json()[-1]["display_name"] == "laoli"


def test_create_account_validation(client):
    def create(**body):
        return client.post(f"{API}/accounts", json={"username": "xiaowang", "password": "long-enough", **body},
                           headers=ADMIN)

    assert create(username="ab").status_code == 400
    assert create(username="小王").status_code == 400
    assert create(password="short").status_code == 400
    assert create(username="OPS").status_code == 409
    assert client.post(f"{API}/accounts", json={"username": "x"}, headers=ADMIN).status_code == 400


def test_change_own_password(client):
    old_token = admin_login(client).json()["token"]
    r = client.post(f"{API}/me/password", json={"old_password": ADMIN_PASSWORD, "new_password": "brand-new-pass"},
                    headers=bearer(old_token))
    assert r.status_code == 200, r.text
    # the returned token works; older sessions are signed out
    assert client.get(f"{API}/me", headers=bearer(r.json()["token"])).status_code == 200
    assert client.get(f"{API}/me", headers=bearer(old_token)).status_code == 401
    assert admin_login(client).status_code == 401
    assert admin_login(client, password="brand-new-pass").status_code == 200


def test_change_own_password_checks(client):
    def change(old, new):
        return client.post(f"{API}/me/password", json={"old_password": old, "new_password": new}, headers=ADMIN)

    assert change("wrong-old-pass", "brand-new-pass").status_code == 400
    assert change(ADMIN_PASSWORD, ADMIN_PASSWORD).status_code == 400
    assert change(ADMIN_PASSWORD, "short").status_code == 400
    assert client.get(f"{API}/me", headers=ADMIN).status_code == 200  # nothing changed


def test_reset_other_password_signs_them_out_and_unlocks(client):
    acc = new_account(client)
    their_token = admin_login(client, "xiaowang", "xiaowang-pass").json()["token"]
    for _ in range(MAX_FAILED_LOGINS):
        admin_login(client, "xiaowang", "nope-nope")
    r = client.post(f"{API}/accounts/{acc['id']}/password", json={"new_password": "reset-pass-1"}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["locked"] is False
    assert client.get(f"{API}/me", headers=bearer(their_token)).status_code == 401
    assert admin_login(client, "xiaowang", "reset-pass-1").status_code == 200


def test_cannot_reset_own_password_via_reset(client):
    r = client.post(f"{API}/accounts/1/password", json={"new_password": "reset-pass-1"}, headers=ADMIN)
    assert r.status_code == 400
    assert client.post(f"{API}/accounts/999/password", json={"new_password": "reset-pass-1"},
                       headers=ADMIN).status_code == 404


def test_disable_and_enable_account(client):
    acc = new_account(client)
    their_token = admin_login(client, "xiaowang", "xiaowang-pass").json()["token"]
    r = client.patch(f"{API}/accounts/{acc['id']}", json={"is_active": False}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert client.get(f"{API}/stats", headers=bearer(their_token)).status_code == 401
    assert admin_login(client, "xiaowang", "xiaowang-pass").status_code == 401

    client.patch(f"{API}/accounts/{acc['id']}", json={"is_active": True, "display_name": "王师傅"}, headers=ADMIN)
    r = admin_login(client, "xiaowang", "xiaowang-pass")
    assert r.status_code == 200 and r.json()["account"]["display_name"] == "王师傅"


def test_cannot_disable_self(client):
    r = client.patch(f"{API}/accounts/1", json={"is_active": False}, headers=ADMIN)
    assert r.status_code == 400
    assert client.get(f"{API}/me", headers=ADMIN).status_code == 200
    assert client.patch(f"{API}/accounts/999", json={"is_active": False}, headers=ADMIN).status_code == 404


def test_account_management_requires_login(client):
    assert client.get(f"{API}/accounts").status_code == 401
    assert client.post(f"{API}/accounts", json={"username": "a1b2c3", "password": "long-enough"}).status_code == 401
    assert client.get(f"{API}/me").status_code == 401


def test_failed_login_counts_against_the_latest_counter(client, session_factory):
    """authenticate() must re-read the account under a row lock: a session holding a stale
    copy (as a concurrent request would) must not overwrite failures counted meanwhile."""
    from app.models import AdminAccount
    from app.services import admin_accounts as svc

    with session_factory() as stale:
        held = stale.scalar(svc.select(AdminAccount).where(AdminAccount.username == ADMIN_USERNAME))
        stale.commit()  # end the read; the loaded object stays in the identity map
        assert held.failed_logins == 0
        for _ in range(MAX_FAILED_LOGINS - 1):
            assert admin_login(client, password="nope-nope").json()["detail"] == LOGIN_FAILED
        try:
            svc.authenticate(stale, ADMIN_USERNAME, "nope-nope")
        except svc.AdminAccountError as e:
            assert e.message == LOCKED
        else:
            raise AssertionError("wrong password accepted")
        stale.commit()
    assert admin_login(client).json()["detail"] == LOCKED
