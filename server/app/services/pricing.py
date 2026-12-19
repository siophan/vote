"""Flower rate and cash-order quoting. Amounts are cents; the rate is flowers per 1 yuan."""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import bad_request
from app.models import AppSetting, Product

DEFAULT_FLOWER_RATE = 100
STOREFRONT_DEDUCT_PERCENT = 20
MIN_RATE, MAX_RATE = 1, 10000
_RATE_KEY = "flower_rate"


def get_flower_rate(db: Session) -> int:
    row = db.get(AppSetting, _RATE_KEY)
    if row is None or not isinstance(row.value, int) or isinstance(row.value, bool):
        return DEFAULT_FLOWER_RATE
    return row.value


def set_flower_rate(db: Session, rate: int) -> int:
    """Caller commits."""
    if not MIN_RATE <= rate <= MAX_RATE:
        raise bad_request("汇率需在 1–10000 之间")
    row = db.get(AppSetting, _RATE_KEY)
    if row is None:
        db.add(AppSetting(key=_RATE_KEY, value=rate))
    else:
        row.value = rate
    return rate


@dataclass(frozen=True)
class Quote:
    cash_total: int
    deduct_cash: int
    deduct_flowers: int
    pay_amount: int
    flower_rate: int
    flower_balance: int


def deduction_cap(product: Product) -> int:
    if product.storefront:
        return min(product.max_deduct_cash, product.cash_price * STOREFRONT_DEDUCT_PERCENT // 100)
    return product.max_deduct_cash


def quote(product: Product, balance: int, use_flowers: bool, rate: int) -> Quote:
    cash_total = product.cash_price
    deduct_cash = deduct_flowers = 0
    if use_flowers and product.max_deduct_cash > 0 and balance > 0:
        affordable = balance * 100 // rate
        limit = min(deduction_cap(product), affordable)
        # Whole flowers first (never more than the limit is worth), then the cash they cover,
        # rounded up to the cent: the flowers taken are never worth more than the cash taken
        # off. Rounding the flowers up instead would charge up to a whole flower (1 yuan at
        # rate 1) for a fraction of one. At the default rate 100 both are the limit itself.
        deduct_flowers = limit * rate // 100
        deduct_cash = -(-deduct_flowers * 100 // rate)
    return Quote(
        cash_total=cash_total,
        deduct_cash=deduct_cash,
        deduct_flowers=deduct_flowers,
        pay_amount=cash_total - deduct_cash + (product.buyer_shipping_cents or 0),
        flower_rate=rate,
        flower_balance=balance,
    )


def cash_pay_enabled() -> bool:
    return get_settings().WECHAT_PAY_MODE != "off"


def require_cash_pay() -> None:
    if not cash_pay_enabled():
        raise bad_request("现金支付暂未开通")
