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
        Settings(WECHAT_PAY_MODE="live", _env_file=None)
    merchant = {k: "x" for k in (
        "WECHAT_PAY_MCHID", "WECHAT_PAY_APIV3_KEY", "WECHAT_PAY_CERT_SERIAL", "WECHAT_PAY_PRIVATE_KEY_PATH",
        "WECHAT_PAY_PUBLIC_KEY_ID", "WECHAT_PAY_PUBLIC_KEY_PATH", "WECHAT_PAY_NOTIFY_BASE",
    )}
    with pytest.raises(ValueError, match=r"requires: WECHAT_APPID \["):
        Settings(WECHAT_PAY_MODE="live", WECHAT_APPID="", _env_file=None, **merchant)
    assert Settings(WECHAT_PAY_MODE="live", WECHAT_APPID="wx1", _env_file=None, **merchant).WECHAT_APPID == "wx1"
