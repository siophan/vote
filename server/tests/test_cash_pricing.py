import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.models import Product
from app.services.pricing import get_flower_rate, quote, set_flower_rate


def _product(**kw) -> Product:
    base = dict(name="x", price=0, kind="goods", cash_price=3990, max_deduct_cash=1500)
    base.update(kw)
    return Product(**base)


def test_quote_full_cap():
    q = quote(_product(), balance=2300, use_flowers=True, rate=100)
    assert (q.cash_total, q.deduct_cash, q.deduct_flowers, q.pay_amount) == (3990, 1500, 1500, 2490)
    assert q.flower_rate == 100 and q.flower_balance == 2300


def test_quote_balance_below_cap():
    q = quote(_product(), balance=800, use_flowers=True, rate=100)
    assert (q.deduct_cash, q.deduct_flowers, q.pay_amount) == (800, 800, 3190)


def test_quote_no_flowers():
    q = quote(_product(), balance=2300, use_flowers=False, rate=100)
    assert (q.deduct_cash, q.deduct_flowers, q.pay_amount) == (0, 0, 3990)


def test_quote_cap_zero():
    q = quote(_product(max_deduct_cash=0), balance=9999, use_flowers=True, rate=100)
    assert (q.deduct_cash, q.deduct_flowers, q.pay_amount) == (0, 0, 3990)


def test_quote_rate_not_dividing():
    q = quote(_product(), balance=7, use_flowers=True, rate=150)
    assert q.deduct_cash == 4
    assert q.deduct_flowers == 6
    assert q.deduct_flowers <= 7


def test_quote_zero_balance():
    q = quote(_product(), balance=0, use_flowers=True, rate=100)
    assert (q.deduct_cash, q.deduct_flowers, q.pay_amount) == (0, 0, 3990)


def test_flower_rate_default_and_set(db):
    assert get_flower_rate(db) == 100
    assert set_flower_rate(db, 250) == 250
    db.commit()
    assert get_flower_rate(db) == 250
    for bad in (0, 10001):
        with pytest.raises(HTTPException) as e:
            set_flower_rate(db, bad)
        assert e.value.status_code == 400
        assert e.value.detail == "汇率需在 1–10000 之间"


def test_product_constraint_rejects_cap_ge_price(db):
    db.add(_product(name="bad", cash_price=1000, max_deduct_cash=1000))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_live_mode_requires_merchant_config():
    with pytest.raises(ValueError, match="WECHAT_PAY_MCHID"):
        Settings(WECHAT_PAY_MODE="live", WECHAT_MOCK_LOGIN=False, _env_file=None)
    merchant = {k: "x" for k in (
        "WECHAT_PAY_MCHID", "WECHAT_PAY_APIV3_KEY", "WECHAT_PAY_CERT_SERIAL", "WECHAT_PAY_PRIVATE_KEY_PATH",
        "WECHAT_PAY_PUBLIC_KEY_ID", "WECHAT_PAY_PUBLIC_KEY_PATH", "WECHAT_PAY_NOTIFY_BASE",
    )}
    with pytest.raises(ValueError, match=r"requires: WECHAT_APPID \["):
        Settings(WECHAT_PAY_MODE="live", WECHAT_APPID="", WECHAT_MOCK_LOGIN=False, _env_file=None, **merchant)
    assert Settings(WECHAT_PAY_MODE="live", WECHAT_APPID="wx1", WECHAT_MOCK_LOGIN=False,
                    _env_file=None, **merchant).WECHAT_APPID == "wx1"


def test_quote_rate_below_100_does_not_round_flowers_up():
    # rate 1: 1 flower = 1 yuan. A 15.50 cap takes 15 flowers for 15.00, never 16 for 15.50.
    q = quote(_product(cash_price=10000, max_deduct_cash=1550), balance=100, use_flowers=True, rate=1)
    assert (q.deduct_cash, q.deduct_flowers, q.pay_amount) == (1500, 15, 8500)
    # Storefront cap 20% of 39.90 = 7.98: 7 flowers for 7.00.
    q = quote(_product(max_deduct_cash=798, storefront=True), balance=100, use_flowers=True, rate=1)
    assert (q.deduct_cash, q.deduct_flowers) == (700, 7)
    # Below one flower's worth: no deduction at all.
    q = quote(_product(max_deduct_cash=99), balance=100, use_flowers=True, rate=1)
    assert (q.deduct_cash, q.deduct_flowers, q.pay_amount) == (0, 0, 3990)


@pytest.mark.parametrize("rate", [1, 3, 7, 33, 99, 100, 101, 150, 250, 333, 10000])
def test_quote_flowers_never_worth_more_than_the_deduction(rate):
    for cap in (0, 1, 5, 99, 101, 798, 1499, 1550):
        for balance in (1, 2, 7, 15, 99, 1000, 100000):
            q = quote(_product(cash_price=3990, max_deduct_cash=cap), balance, True, rate)
            assert q.deduct_flowers <= balance and q.deduct_cash <= cap
            assert q.deduct_flowers * 100 <= q.deduct_cash * rate  # flowers' worth <= cash taken off
            assert q.deduct_cash * rate < q.deduct_flowers * 100 + rate  # ...by less than one flower
            assert q.pay_amount == 3990 - q.deduct_cash


def test_quote_default_rate_unchanged():
    for cap in (0, 1, 798, 1500):
        for balance in (0, 1, 799, 800, 2300):
            q = quote(_product(max_deduct_cash=cap), balance, True, 100)
            assert q.deduct_cash == q.deduct_flowers == min(cap, balance)
