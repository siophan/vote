"""Payment clients (WeChat Pay v3 live client and the mock client).

Callers must do ``from app import pay`` and call ``pay.pay_client_for(db)``
(tests monkeypatch that attribute to inject a client).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
import logging
from functools import lru_cache
from typing import TYPE_CHECKING, Protocol

from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import bad_request

if TYPE_CHECKING:
    from app.pay.wechat import WechatPayClient

log = logging.getLogger(__name__)


class PayError(Exception):
    """A pay API call failed: network error, non-2xx, or an unverifiable response.

    For non-2xx responses `status_code` and WeChat's error `code` are set."""

    def __init__(self, message: str, status_code: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def refund_matches(data: dict, trade_no: str, refund_no: str, amount: int, total: int) -> bool:
    """Compare merchant amounts, not the payer's discounted amount."""
    values = data.get("amount")
    return (data.get("out_trade_no") == trade_no and data.get("out_refund_no") == refund_no
            and isinstance(values, dict) and type(values.get("refund")) is int
            and type(values.get("total")) is int and values["refund"] == amount
            and values["total"] == total and values.get("currency", "CNY") == "CNY")


class RefundMismatch(PayError):
    def __init__(self, response: dict):
        super().__init__("refund response does not match the request")
        self.response = response


class NotifyError(Exception):
    """A callback failed signature verification or decryption."""


@dataclass
class TradeState:
    # WeChat trade_state: SUCCESS / NOTPAY / CLOSED / REFUND / ..., or NOT_EXIST when
    # WeChat has no such order (404 ORDER_NOT_EXIST: it was never prepaid).
    state: str
    transaction_id: str | None
    amount: int | None  # cents


class PayClient(Protocol):
    def prepay(
        self, out_trade_no: str, description: str, amount: int, openid: str, time_expire: datetime
    ) -> str: ...

    def pay_params(self, prepay_id: str) -> dict: ...

    def query(self, out_trade_no: str) -> TradeState: ...

    def close(self, out_trade_no: str) -> None: ...

    def refund(self, out_trade_no: str, out_refund_no: str, amount: int, *, total: int | None = None) -> str: ...

    def parse_notify(self, headers: Mapping[str, str], body: bytes) -> dict: ...


@lru_cache
def _live_client() -> "WechatPayClient":
    from app.pay.wechat import WechatPayClient

    return WechatPayClient.from_settings()


def _uses_live_client() -> bool:
    s = get_settings()
    return s.WECHAT_PAY_MODE == "live" or (s.WECHAT_PAY_MODE == "off" and s.merchant_configured)


def pay_available() -> bool:
    """Whether a pay client exists to settle existing orders (notifies, closing, refunds).
    Taking new cash orders is a separate switch: `pricing.cash_pay_enabled`."""
    return get_settings().WECHAT_PAY_MODE == "mock" or _uses_live_client()


def check_live_client() -> None:
    """Load the live client now (key files, APIv3 key). In live a misconfiguration stops
    startup instead of failing every pay request. In off (settling existing orders only) it is
    logged and startup goes on: switching to off must keep the rest of the app up when pay
    breaks; notifies then answer 500 (WeChat retries) and closing / refunds log errors."""
    if not _uses_live_client():
        return
    if get_settings().WECHAT_PAY_MODE == "live":
        _live_client()
        return
    try:
        _live_client()
    except Exception:
        log.exception("WeChat Pay client failed to load in off mode; existing orders cannot be settled")


def pay_client_for(db: Session) -> PayClient:
    if get_settings().WECHAT_PAY_MODE == "mock":
        from app.pay.mock import MockPayClient

        return MockPayClient(db)
    if _uses_live_client():
        return _live_client()
    raise bad_request("现金支付暂未开通")
