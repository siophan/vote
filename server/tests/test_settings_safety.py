"""Startup refuses settings that would let anyone forge a login (docs/bugs.md #1)."""
import pytest

from app.config import Settings

STRONG = "x" * 32


@pytest.mark.parametrize("secret", ["change-me", "please-change-me-to-a-long-random-string", "short-secret"])
def test_weak_jwt_secret_stops_startup(secret):
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(JWT_SECRET=secret, WECHAT_MOCK_LOGIN=False, _env_file=None)


def test_mock_login_is_off_by_default():
    assert Settings(JWT_SECRET=STRONG, _env_file=None, WECHAT_MOCK_LOGIN=False).WECHAT_MOCK_LOGIN is False
    assert Settings.model_fields["WECHAT_MOCK_LOGIN"].default is False


def test_mock_login_with_real_wechat_secret_stops_startup():
    with pytest.raises(ValueError, match="WECHAT_MOCK_LOGIN"):
        Settings(JWT_SECRET=STRONG, WECHAT_MOCK_LOGIN=True, WECHAT_SECRET="real", _env_file=None)


def test_mock_login_with_live_pay_stops_startup():
    merchant = {k: "x" for k in (
        "WECHAT_APPID", "WECHAT_PAY_MCHID", "WECHAT_PAY_APIV3_KEY", "WECHAT_PAY_CERT_SERIAL",
        "WECHAT_PAY_PRIVATE_KEY_PATH", "WECHAT_PAY_PUBLIC_KEY_ID", "WECHAT_PAY_PUBLIC_KEY_PATH",
        "WECHAT_PAY_NOTIFY_BASE",
    )}
    with pytest.raises(ValueError, match="WECHAT_MOCK_LOGIN"):
        Settings(JWT_SECRET=STRONG, WECHAT_MOCK_LOGIN=True, WECHAT_PAY_MODE="live", _env_file=None, **merchant)


def test_local_development_keeps_mock_login():
    s = Settings(JWT_SECRET=STRONG, WECHAT_MOCK_LOGIN=True, WECHAT_SECRET="", WECHAT_PAY_MODE="mock", _env_file=None)
    assert s.WECHAT_MOCK_LOGIN is True
