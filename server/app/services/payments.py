"""Cash orders: creation, pay params, and the pay-state transitions.

Lock order: creating an order locks user → product (done by `create_order`);
everything else locks the order first. Functions here commit.
"""

import logging
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import exists, select, update
from sqlalchemy.orm import Session

from app import pay
from app.config import get_settings
from app.errors import bad_request, not_found
from app.models import Order, Payment, Product, User
from app.pay import PayClient, PayError
from app.rules import china_day
from app.schemas import Address, PayParams
from app.services.ledger import apply_delta, lock_user
from app.services.orders import (
    ADDRESS_REQUIRED,
    ORDER_NOT_FOUND,
    OUT_OF_STOCK,
    address_complete,
    lock_order,
)
from app.services.presenters import aware
from app.services.pricing import get_flower_rate, quote, require_cash_pay

log = logging.getLogger(__name__)

CASH_QTY_ONLY_ONE = "现金商品每单只能买 1 件"
DUPLICATE_PENDING = "你有一笔该商品的待付款订单，请先去支付或取消"
ORDER_EXPIRED = "订单已超时，请重新下单"
NOT_PENDING_PAYMENT = "只有待付款的订单可以支付"
PREPAY_FAILED = "微信支付暂时不可用，请稍后再试"
PREPAY_REUSE_WINDOW = timedelta(hours=2)
# Paid already, or further along: a repeated "paid" signal is a no-op.
PAID_STATUSES = frozenset({"pending_shipment", "shipped", "completed", "refunding", "refunded"})


class PayAmountMismatch(Exception):
    """The amount WeChat reports differs from the order's pay_amount (recorded as abnormal)."""


def pay_unavailable() -> HTTPException:
    return HTTPException(status_code=502, detail=PREPAY_FAILED)


def _out_trade_no(order_id: int) -> str:
    # LHL + yyyymmdd + 8-digit order id + 4 random digits = 23 chars (WeChat allows 32).
    return f"LHL{china_day():%Y%m%d}{order_id:08d}{secrets.randbelow(10000):04d}"


def create_cash_order(
    db: Session, user: User, product: Product, address: Address | None, quantity: int, use_flowers: bool
) -> Order:
    """`user` and `product` are already row-locked by `create_order`."""
    require_cash_pay()
    if quantity != 1:
        raise bad_request(CASH_QTY_ONLY_ONE)
    if not address_complete(address):
        raise bad_request(ADDRESS_REQUIRED)
    if product.stock < 1:
        raise bad_request(OUT_OF_STOCK)
    pending = db.scalar(select(exists().where(
        Order.user_id == user.id, Order.product_id == product.id, Order.status == "pending_payment",
    )))
    if pending:
        raise bad_request(DUPLICATE_PENDING)

    # Priced from the locked balance, not from any quote the client saw earlier.
    q = quote(product, user.flower_balance, use_flowers, get_flower_rate(db))
    product.stock = product.stock - 1
    order = Order(
        user_id=user.id,
        product_id=product.id,
        quantity=1,
        unit_price=q.deduct_flowers,
        total_price=q.deduct_flowers,
        status="pending_payment",
        address=address.model_dump(),
        cash_total=q.cash_total,
        deduct_cash=q.deduct_cash,
        deduct_flowers=q.deduct_flowers,
        pay_amount=q.pay_amount,
        flower_rate=q.flower_rate,
        expire_at=datetime.now(UTC) + timedelta(minutes=get_settings().ORDER_PAY_TIMEOUT_MINUTES),
    )
    db.add(order)
    db.flush()
    if q.deduct_flowers:
        apply_delta(db, user, -q.deduct_flowers, "cash_deduct", ref_type="order", ref_id=order.id)
    order.out_trade_no = _out_trade_no(order.id)
    db.add(Payment(order_id=order.id, kind="pay", out_no=order.out_trade_no, amount=q.pay_amount,
                   status="pending"))
    db.commit()
    db.refresh(order)
    return order


def lock_user_order(db: Session, user: User, order_id: int) -> Order:
    """Lock an order owned by `user`; someone else's order is reported as missing."""
    order = lock_order(db, order_id)
    if order.user_id != user.id:
        raise not_found(ORDER_NOT_FOUND)
    return order


def request_pay_params(db: Session, user: User, order_id: int) -> PayParams:
    require_cash_pay()
    order = lock_user_order(db, user, order_id)
    if order.status != "pending_payment":
        raise bad_request(NOT_PENDING_PAYMENT)
    now = datetime.now(UTC)
    if aware(order.expire_at) <= now:
        try:
            close_order(db, order, pay.pay_client_for(db))
        except PayError:
            log.exception("closing expired order %s failed", order.id)
            db.rollback()
        except PayAmountMismatch:
            pass  # mark_paid committed the pay row as abnormal and logged it
        raise bad_request(ORDER_EXPIRED)

    client = pay.pay_client_for(db)
    fresh = order.prepay_id and order.prepay_at and now - aware(order.prepay_at) < PREPAY_REUSE_WINDOW
    if not fresh:
        try:
            prepay_id = client.prepay(
                order.out_trade_no, order.product.name[:127], order.pay_amount, user.openid,
                aware(order.expire_at),
            )
        except PayError:
            log.exception("prepay failed for order %s", order.id)
            db.rollback()
            raise pay_unavailable() from None
        order.prepay_id = prepay_id
        order.prepay_at = now
    prepay_id = order.prepay_id
    db.commit()
    params = client.pay_params(prepay_id)
    return PayParams(**params, mock=get_settings().WECHAT_PAY_MODE == "mock")


def _pay_row(db: Session, order: Order) -> Payment:
    return db.scalars(
        select(Payment).where(
            Payment.order_id == order.id, Payment.kind == "pay", Payment.out_no == order.out_trade_no
        )
    ).one()


def mark_paid(db: Session, order: Order, transaction_id: str, amount: int, raw: dict | None) -> Order:
    """WeChat says this order is paid. The caller holds the order lock. Idempotent; commits.

    Raises PayAmountMismatch (after committing the pay row as `abnormal`) when
    `amount` differs from what the order asked for; the order is left as is."""
    if order.status in PAID_STATUSES:
        return order
    row = _pay_row(db, order)
    if amount != order.pay_amount:
        log.error(
            "pay amount mismatch on order %s (%s): expected %s, got %s",
            order.id, order.out_trade_no, order.pay_amount, amount,
        )
        row.status = "abnormal"
        row.wx_id = transaction_id
        if raw is not None:
            row.notify_raw = raw
        db.commit()
        raise PayAmountMismatch(order.out_trade_no)

    row.status = "success"
    row.wx_id = transaction_id
    if raw is not None:
        row.notify_raw = raw
    if order.status == "pending_payment":
        order.status = "pending_shipment"
        order.transaction_id = transaction_id
        order.paid_at = datetime.now(UTC)
    else:
        # closed / cancelled: paid after the order was closed. Auto-refund arrives in Task 7.
        log.error("order %s (%s) paid while %s; needs a refund", order.id, order.out_trade_no, order.status)
    db.commit()
    db.refresh(order)
    return order


def record_pay_abnormal(db: Session, order: Order, transaction_id: str | None, raw: dict | None) -> None:
    """Flag the order's pay row `abnormal` (e.g. a notify for another merchant). The caller holds the
    order lock. Never downgrades a payment that already succeeded; commits."""
    if order.status not in PAID_STATUSES:
        row = _pay_row(db, order)
        if row.status != "success":
            row.status = "abnormal"
            if transaction_id:
                row.wx_id = transaction_id
            if raw is not None:
                row.notify_raw = raw
    db.commit()


def sync_order(db: Session, user: User, order_id: int) -> Order:
    """Ask WeChat whether a pending order has been paid (the client calls this after paying)."""
    order = lock_user_order(db, user, order_id)
    if order.status != "pending_payment":
        db.commit()
        return order
    try:
        state = pay.pay_client_for(db).query(order.out_trade_no)
    except PayError:
        log.exception("pay query failed for order %s", order.id)
        db.commit()
        return order
    if state.state != "SUCCESS":
        db.commit()
        return order
    try:
        return mark_paid(db, order, state.transaction_id, state.amount, None)
    except PayAmountMismatch:
        db.refresh(order)
        return order


def close_order(db: Session, order: Order, client: PayClient) -> Order:
    """Close an unpaid order and give back its flowers and stock. The caller holds the order lock.

    Asks WeChat first: an order that turns out to be paid goes through `mark_paid` instead
    (which may raise PayAmountMismatch). A PayError from query/close propagates with nothing
    changed; the caller rolls back. Commits otherwise. A no-op unless `pending_payment`."""
    if order.status != "pending_payment":
        return order
    state = client.query(order.out_trade_no)
    if state.state == "SUCCESS":
        return mark_paid(db, order, state.transaction_id, state.amount, None)
    # NOTPAY / NOT_EXIST (never prepaid) / ...: close on WeChat's side, then locally.
    # Already CLOSED there: a repeat close may be rejected, so only close locally.
    if state.state != "CLOSED":
        client.close(order.out_trade_no)
    order.status = "closed"
    order.closed_at = datetime.now(UTC)
    _pay_row(db, order).status = "closed"
    if order.deduct_flowers:
        user = lock_user(db, order.user_id)  # order → user → product
        apply_delta(db, user, order.deduct_flowers, "refund", ref_type="order", ref_id=order.id)
    db.execute(
        update(Product).where(Product.id == order.product_id)
        .values(stock=Product.stock + order.quantity)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    db.refresh(order)
    return order


def cancel_unpaid(db: Session, order: Order) -> Order:
    """The user cancels a `pending_payment` order (locked by the caller). If WeChat says it
    was paid meanwhile, it becomes paid instead. Commits."""
    try:
        return close_order(db, order, pay.pay_client_for(db))
    except PayError:
        log.exception("closing order %s on cancel failed", order.id)
        db.rollback()
        raise pay_unavailable() from None
    except PayAmountMismatch:
        db.refresh(order)
        return order


def close_expired(db: Session, *, user_id: int | None = None) -> int:
    """Close the expired `pending_payment` orders (only `user_id`'s when given); returns how
    many were closed. One transaction per order: a failing order is rolled back and logged,
    and the rest still run. Orders whose pay row is `abnormal` are left for an operator."""
    if get_settings().WECHAT_PAY_MODE == "off":
        return 0
    now = datetime.now(UTC)
    stmt = select(Order.id).where(Order.status == "pending_payment", Order.expire_at <= now)
    if user_id is not None:
        stmt = stmt.where(Order.user_id == user_id)
    order_ids = db.scalars(stmt.order_by(Order.id)).all()
    if not order_ids:
        return 0
    client = pay.pay_client_for(db)
    closed = 0
    for order_id in order_ids:
        try:
            order = lock_order(db, order_id)
            if order.status != "pending_payment" or aware(order.expire_at) > now:
                db.rollback()
                continue
            if _pay_row(db, order).status == "abnormal":
                log.warning(
                    "expired order %s (%s) has an abnormal payment; not closing", order.id, order.out_trade_no
                )
                db.rollback()
                continue
            if close_order(db, order, client).status == "closed":
                closed += 1
        except PayAmountMismatch:
            continue  # mark_paid committed the pay row as abnormal and logged it
        except Exception:
            log.exception("closing expired order %s failed", order_id)
            db.rollback()
    return closed
