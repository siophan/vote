"""WeChat Pay APIv3 client (JSAPI / mini-program), "WeChat Pay public key" mode.

- Requests are signed SHA256-RSA (PKCS#1 v1.5) with the merchant private key over
  "METHOD\\nURL\\ntimestamp\\nnonce\\nbody\\n" (schema WECHATPAY2-SHA256-RSA2048).
- Responses and callbacks are verified with the WeChat Pay public key over
  "timestamp\\nnonce\\nbody\\n"; Wechatpay-Serial must equal the configured key ID
  and the timestamp must be within 5 minutes.
- Callback resources are AEAD_AES_256_GCM-encrypted with the APIv3 key.

No database access here. Never log the private key or the APIv3 key.
"""

import base64
import binascii
import json
import secrets
import time
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import httpx
from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import get_settings
from app.pay import NotifyError, PayError, RefundMismatch, TradeState, refund_matches

API_BASE = "https://api.mch.weixin.qq.com"
AUTH_SCHEMA = "WECHATPAY2-SHA256-RSA2048"
MAX_CLOCK_SKEW_SECONDS = 300
CHINA_TZ = timezone(timedelta(hours=8))
REFUND_STATUSES = ("SUCCESS", "PROCESSING")


class _SignatureError(Exception):
    pass


def _order_not_exist(exc: PayError) -> bool:
    return exc.status_code == 404 and exc.code == "ORDER_NOT_EXIST"


class WechatPayClient:
    def __init__(
        self,
        mchid: str,
        appid: str,
        cert_serial: str,
        private_key: RSAPrivateKey,
        public_key_id: str,
        public_key: RSAPublicKey,
        apiv3_key: str,
        notify_base: str,
        http: httpx.Client,
    ):
        if len(apiv3_key.encode()) != 32:
            raise ValueError("WECHAT_PAY_APIV3_KEY must be 32 bytes")
        self.mchid = mchid
        self.appid = appid
        self.cert_serial = cert_serial
        self._private_key = private_key
        self.public_key_id = public_key_id
        self._public_key = public_key
        self._aesgcm = AESGCM(apiv3_key.encode())
        self.notify_base = notify_base.rstrip("/")
        self.http = http

    def __repr__(self) -> str:
        return f"WechatPayClient(mchid={self.mchid!r}, appid={self.appid!r})"

    @classmethod
    def from_settings(cls, http: httpx.Client | None = None) -> "WechatPayClient":
        s = get_settings()
        private_key = serialization.load_pem_private_key(
            Path(s.WECHAT_PAY_PRIVATE_KEY_PATH).read_bytes(), password=None
        )
        public_key = serialization.load_pem_public_key(
            Path(s.WECHAT_PAY_PUBLIC_KEY_PATH).read_bytes()
        )
        if not isinstance(private_key, RSAPrivateKey) or not isinstance(public_key, RSAPublicKey):
            raise ValueError("WeChat Pay keys must be RSA")
        return cls(
            mchid=s.WECHAT_PAY_MCHID,
            appid=s.WECHAT_APPID,
            cert_serial=s.WECHAT_PAY_CERT_SERIAL,
            private_key=private_key,
            public_key_id=s.WECHAT_PAY_PUBLIC_KEY_ID,
            public_key=public_key,
            apiv3_key=s.WECHAT_PAY_APIV3_KEY,
            notify_base=s.WECHAT_PAY_NOTIFY_BASE,
            http=http or httpx.Client(timeout=10.0),
        )

    # ---- signing / verification ----

    def _sign(self, message: str) -> str:
        sig = self._private_key.sign(message.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
        return base64.b64encode(sig).decode()

    def _verify(self, headers: Mapping[str, str], body: bytes) -> None:
        """Verify a response / callback signed with the WeChat Pay public key.
        `headers` must support case-insensitive lookup by lowercase name."""
        serial = headers.get("wechatpay-serial")
        timestamp = headers.get("wechatpay-timestamp")
        nonce = headers.get("wechatpay-nonce")
        signature = headers.get("wechatpay-signature")
        if not (serial and timestamp and nonce and signature):
            raise _SignatureError("missing Wechatpay-* signature headers")
        if serial != self.public_key_id:
            raise _SignatureError(f"unexpected Wechatpay-Serial {serial!r}")
        try:
            ts = int(timestamp)
        except ValueError as exc:
            raise _SignatureError("bad Wechatpay-Timestamp") from exc
        if abs(time.time() - ts) > MAX_CLOCK_SKEW_SECONDS:
            raise _SignatureError("Wechatpay-Timestamp out of range")
        message = f"{timestamp}\n{nonce}\n".encode() + body + b"\n"
        try:
            self._public_key.verify(
                base64.b64decode(signature, validate=True),
                message,
                padding.PKCS1v15(),
                hashes.SHA256(),
            )
        except (InvalidSignature, binascii.Error, ValueError) as exc:
            raise _SignatureError("signature mismatch") from exc

    # ---- HTTP ----

    def _request(self, method: str, url_path: str, payload: dict | None = None) -> dict | None:
        body = ""
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        timestamp = str(int(time.time()))
        nonce = secrets.token_hex(16)
        signature = self._sign(f"{method}\n{url_path}\n{timestamp}\n{nonce}\n{body}\n")
        headers = {
            "Authorization": (
                f'{AUTH_SCHEMA} mchid="{self.mchid}",nonce_str="{nonce}",'
                f'signature="{signature}",timestamp="{timestamp}",serial_no="{self.cert_serial}"'
            ),
            "Accept": "application/json",
            "Wechatpay-Serial": self.public_key_id,
        }
        if payload is not None:
            headers["Content-Type"] = "application/json"
        try:
            resp = self.http.request(
                method, API_BASE + url_path, content=body.encode("utf-8") or None, headers=headers
            )
        except httpx.HTTPError as exc:
            raise PayError(f"{method} {url_path}: network error {type(exc).__name__}") from exc
        if not resp.is_success:
            code = message = None
            try:
                err = resp.json()
            except ValueError:
                err = None
            if isinstance(err, dict):
                code = err.get("code") if isinstance(err.get("code"), str) else None
                message = err.get("message") if isinstance(err.get("message"), str) else None
            detail = f"HTTP {resp.status_code} {code or ''} {message or ''}".rstrip()
            raise PayError(
                f"{method} {url_path}: {detail}", status_code=resp.status_code, code=code
            )
        try:
            self._verify(resp.headers, resp.content)
        except _SignatureError as exc:
            raise PayError(f"{method} {url_path}: response verification failed: {exc}") from exc
        if not resp.content:
            return None
        try:
            data = resp.json()
        except ValueError as exc:
            raise PayError(f"{method} {url_path}: response is not JSON") from exc
        if not isinstance(data, dict):
            raise PayError(f"{method} {url_path}: response is not a JSON object")
        return data

    # ---- API ----

    def prepay(
        self, out_trade_no: str, description: str, amount: int, openid: str, time_expire: datetime
    ) -> str:
        if time_expire.tzinfo is None:  # naive datetimes in this project are UTC
            time_expire = time_expire.replace(tzinfo=UTC)
        data = self._request(
            "POST",
            "/v3/pay/transactions/jsapi",
            {
                "appid": self.appid,
                "mchid": self.mchid,
                "description": description,
                "out_trade_no": out_trade_no,
                "time_expire": time_expire.astimezone(CHINA_TZ).isoformat(timespec="seconds"),
                "notify_url": f"{self.notify_base}/notify",
                "amount": {"total": amount, "currency": "CNY"},
                "payer": {"openid": openid},
            },
        )
        prepay_id = (data or {}).get("prepay_id")
        if not prepay_id:
            raise PayError("jsapi prepay: no prepay_id in response")
        return prepay_id

    def pay_params(self, prepay_id: str) -> dict:
        timestamp = str(int(time.time()))
        nonce = secrets.token_hex(16)
        package = f"prepay_id={prepay_id}"
        return {
            "timeStamp": timestamp,
            "nonceStr": nonce,
            "package": package,
            "signType": "RSA",
            "paySign": self._sign(f"{self.appid}\n{timestamp}\n{nonce}\n{package}\n"),
        }

    def query(self, out_trade_no: str) -> TradeState:
        """Trade state; NOT_EXIST when WeChat has never seen the order (never prepaid)."""
        try:
            data = self._request(
                "GET",
                f"/v3/pay/transactions/out-trade-no/{quote(out_trade_no, safe='')}"
                f"?mchid={quote(self.mchid, safe='')}",
            ) or {}
        except PayError as exc:
            if _order_not_exist(exc):
                return TradeState(state="NOT_EXIST", transaction_id=None, amount=None)
            raise
        state = data.get("trade_state")
        if not state:
            raise PayError("query: no trade_state in response")
        amount = data.get("amount")
        return TradeState(
            state=state,
            transaction_id=data.get("transaction_id") or None,
            amount=amount.get("total") if isinstance(amount, dict) else None,
        )

    def close(self, out_trade_no: str) -> None:
        """Close an unpaid order; a no-op when WeChat has never seen it."""
        try:
            self._request(
                "POST",
                f"/v3/pay/transactions/out-trade-no/{quote(out_trade_no, safe='')}/close",
                {"mchid": self.mchid},
            )
        except PayError as exc:
            if not _order_not_exist(exc):
                raise

    def refund(self, out_trade_no: str, out_refund_no: str, amount: int, *, total: int | None = None) -> str:
        """Refund the outstanding balance of `amount` cents; returns SUCCESS or PROCESSING."""
        data = self._request(
            "POST",
            "/v3/refund/domestic/refunds",
            {
                "out_trade_no": out_trade_no,
                "out_refund_no": out_refund_no,
                "notify_url": f"{self.notify_base}/refund-notify",
                "amount": {"refund": amount, "total": total if total is not None else amount, "currency": "CNY"},
            },
        ) or {}
        status = data.get("status")
        if status not in REFUND_STATUSES:
            raise PayError(f"refund: unexpected status {status!r}")
        if status == "SUCCESS" and not refund_matches(
                data, out_trade_no, out_refund_no, amount, total if total is not None else amount):
            raise RefundMismatch(data)
        return status

    def parse_notify(self, headers: Mapping[str, str], body: bytes) -> dict:
        """Verify a pay / refund callback and return the decrypted resource."""
        lowered = {k.lower(): v for k, v in headers.items()}
        try:
            self._verify(lowered, body)
        except _SignatureError as exc:
            raise NotifyError(f"notify verification failed: {exc}") from exc
        try:
            resource = json.loads(body)["resource"]
            if resource.get("algorithm") != "AEAD_AES_256_GCM":
                raise NotifyError(f"unsupported algorithm {resource.get('algorithm')!r}")
            associated_data = resource.get("associated_data") or ""
            plaintext = self._aesgcm.decrypt(
                resource["nonce"].encode(),
                base64.b64decode(resource["ciphertext"]),
                associated_data.encode() or None,
            )
            data = json.loads(plaintext)
        except NotifyError:
            raise
        except (InvalidTag, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise NotifyError(f"notify decryption failed: {type(exc).__name__}") from exc
        if not isinstance(data, dict):
            raise NotifyError("notify resource is not an object")
        return data
