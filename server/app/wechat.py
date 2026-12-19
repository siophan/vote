"""WeChat mini-program server APIs: code2session login and access_token based calls."""

import threading
import time
from functools import lru_cache
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from app.config import get_settings

CODE2SESSION_URL = "https://api.weixin.qq.com/sns/jscode2session"
MOCK_OPENID = "mock_dev_user"


class WechatLoginError(Exception):
    pass


@dataclass
class WechatSession:
    openid: str
    unionid: str | None = None


def code2session(code: str, dev_openid: str | None = None) -> WechatSession:
    s = get_settings()
    if s.WECHAT_MOCK_LOGIN:
        return WechatSession(openid=(dev_openid or "").strip() or MOCK_OPENID)
    if not code:
        raise WechatLoginError("缺少登录凭证 code")
    if not s.WECHAT_APPID or not s.WECHAT_SECRET:
        raise WechatLoginError("服务端未配置微信登录")
    params = {
        "appid": s.WECHAT_APPID,
        "secret": s.WECHAT_SECRET,
        "js_code": code,
        "grant_type": "authorization_code",
    }
    try:
        resp = httpx.get(CODE2SESSION_URL, params=params, timeout=8.0)
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise WechatLoginError("微信登录失败，请稍后重试") from exc
    if data.get("errcode") or not data.get("openid"):
        raise WechatLoginError("微信登录失败，请重新进入小程序")
    # session_key is intentionally not persisted (not needed by current features).
    return WechatSession(openid=data["openid"], unionid=data.get("unionid"))


# ---------- server-side mini-program APIs (access_token based) ----------

STABLE_TOKEN_URL = "https://api.weixin.qq.com/cgi-bin/stable_token"
UPLOAD_SHIPPING_INFO_URL = "https://api.weixin.qq.com/wxa/sec/order/upload_shipping_info"
# access_token invalid / expired: fetch a fresh one (force_refresh) and retry once.
TOKEN_ERRCODES = frozenset({40001, 40014, 42001})
TOKEN_EARLY_REFRESH = 300  # seconds before expiry to stop using a cached token


class MiniApiError(Exception):
    def __init__(self, message: str, errcode: int | None = None):
        super().__init__(message)
        self.errcode = errcode


class MiniApi:
    """Calls mini-program server APIs with a cached stable access_token (getStableAccessToken).

    Thread-safe; one instance per process (see `mini_api`). Network failures raise httpx.HTTPError."""

    def __init__(
        self, appid: str, secret: str, http: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.appid = appid
        self._secret = secret
        self.http = http or httpx.Client(timeout=10.0)
        self._clock = clock
        self._lock = threading.Lock()
        self._token: str | None = None
        self._token_until = 0.0

    def __repr__(self) -> str:
        return f"MiniApi(appid={self.appid!r})"

    def _fetch_token(self, force: bool) -> str:
        data = self.http.post(STABLE_TOKEN_URL, json={
            "grant_type": "client_credential", "appid": self.appid, "secret": self._secret,
            "force_refresh": force,
        }).json()
        token = data.get("access_token")
        if not token:
            errcode = data.get("errcode")
            raise MiniApiError(f"stable_token: {errcode} {data.get('errmsg', '')}".strip(), errcode)
        self._token = token
        self._token_until = self._clock() + int(data.get("expires_in", 7200)) - TOKEN_EARLY_REFRESH
        return token

    def _access_token(self, stale: str | None = None) -> str:
        with self._lock:
            if stale is not None and self._token == stale:
                return self._fetch_token(force=True)
            if self._token and self._clock() < self._token_until:
                return self._token
            return self._fetch_token(force=False)

    def call(self, url: str, body: dict) -> dict:
        token = self._access_token()
        data = self.http.post(url, params={"access_token": token}, json=body).json()
        if data.get("errcode") in TOKEN_ERRCODES:
            token = self._access_token(stale=token)
            data = self.http.post(url, params={"access_token": token}, json=body).json()
        errcode = data.get("errcode", 0)
        if errcode:
            raise MiniApiError(f"{errcode} {data.get('errmsg', '')}".strip(), errcode)
        return data

    def upload_shipping_info(self, payload: dict) -> None:
        self.call(UPLOAD_SHIPPING_INFO_URL, payload)

    @lru_cache(maxsize=128)
    def invite_image(self, code: str) -> tuple[bytes, str]:
        return self.scene_image("i=" + code, "release")

    @lru_cache(maxsize=128)
    def scene_image(self, scene: str, env: str) -> tuple[bytes, str]:
        token = self._access_token()
        # check_path=False: WeChat otherwise rejects (41030) a page that is not in the published
        # version yet, e.g. before the first release. Keep trial and release images distinct.
        body = {"page": "pages/home/home", "scene": scene, "width": 430,
                "check_path": False, "env_version": env}
        for attempt in range(2):
            response = self.http.post("https://api.weixin.qq.com/wxa/getwxacodeunlimit",
                                      params={"access_token": token}, json=body)
            response.raise_for_status()
            if response.content.startswith(b"\xff\xd8\xff"):
                return response.content, "image/jpeg"
            if response.content.startswith(b"\x89PNG\r\n\x1a\n"):
                return response.content, "image/png"
            error = response.json().get("errcode")
            if attempt or error not in TOKEN_ERRCODES:
                raise MiniApiError("小程序码生成失败", error)
            token = self._access_token(stale=token)
        raise MiniApiError("小程序码生成失败")


_mini_api: MiniApi | None = None
_mini_api_lock = threading.Lock()


def mini_api() -> MiniApi:
    """The process-wide MiniApi for WECHAT_APPID / WECHAT_SECRET (built on first use)."""
    global _mini_api
    s = get_settings()
    with _mini_api_lock:
        if _mini_api is None or _mini_api.appid != s.WECHAT_APPID:
            _mini_api = MiniApi(s.WECHAT_APPID, s.WECHAT_SECRET)
        return _mini_api
