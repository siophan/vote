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
from app.schemas import Address, ConfirmedQuote, PayParams
from app.services.ledger import apply_delta, lock_user
from app.services.after_sales import check_clear, payment_event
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
ALREADY_PAID = "订单已支付成功，请在订单中查看"
NOT_PENDING_PAYMENT = "只有待付款的订单可以支付"
PREPAY_FAILED = "微信支付暂时不可用，请稍后再试"
PREPAY_REUSE_WINDOW = timedelta(hours=2)
# Paid already, or further along: a repeated "paid" signal is a no-op.
PAID_STATUSES = frozenset({"pending_shipment", "shipped", "completed", "refunding", "refunded"})
# Paid orders an operator may refund (in full: cash and flowers).
REFUNDABLE_STATUSES = frozenset({"pending_shipment", "shipped", "completed"})
NOT_REFUNDABLE = "只有已支付的现金订单可以退款"
NOT_RETRYABLE = "该订单不需要重试退款"
NOT_MARKABLE_OFFLINE = "该订单不需要标记线下退款"
# A refund row WeChat never confirmed (`pending`) or accepted but never reported back on
# (`processing`; bank-card refunds may legitimately take days) counts as stuck after this
# long since its last change, and an operator may retry it (same out_refund_no).
REFUND_STUCK_AFTER = timedelta(minutes=10)
REFUND_PROCESSING_STUCK_AFTER = timedelta(hours=72)
# WeChat v3 caps `description` at 127; counted in UTF-8 bytes to be safe.
DESCRIPTION_MAX_BYTES = 127
# Final WeChat trade states in which the customer's money is not with us: REFUND (paid, then
# refunded outside this system), REVOKED, PAYERROR. WeChat rejects a close for them, so such
# an order is only closed locally (like CLOSED).
CLOSE_LOCALLY_STATES = frozenset({"CLOSED", "REFUND", "REVOKED", "PAYERROR"})


class PayAmountMismatch(Exception):
    """The amount WeChat reports differs from the order's pay_amount (recorded as abnormal)."""


def pay_unavailable() -> HTTPException:
    return HTTPException(status_code=502, detail=PREPAY_FAILED)


def _description(name: str) -> str:
    """`name` cut to at most DESCRIPTION_MAX_BYTES UTF-8 bytes, never mid-character."""
    return name.encode()[:DESCRIPTION_MAX_BYTES].decode("utf-8", "ignore")


def _out_trade_no(order_id: int) -> str:
    # LHL + yyyymmdd + 8-digit order id + 4 random digits = 23 chars (WeChat allows 32).
    return f"LHL{china_day():%Y%m%d}{order_id:08d}{secrets.randbelow(10000):04d}"


def create_cash_order(
    db: Session, user: User, product: Product, address: Address | None, quantity: int, use_flowers: bool,
    expected: ConfirmedQuote | None,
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
        Order.expire_at > datetime.now(UTC),  # an expired one is about to be closed by the job
    )))
    if pending:
        raise bad_request(DUPLICATE_PENDING)

    if expected is None and (product.buyer_shipping_cents or not get_settings().LEGACY_ORDER_CLIENTS):
        raise bad_request("请更新小程序后重新确认结算金额")
    if expected is not None and expected.buyer_id != user.id:
        raise HTTPException(409, "下单账号已变更，请重新确认收货地址和报价")
    # The server computes the binding price only after locking the buyer and product.
    q = quote(product, user.flower_balance, use_flowers, get_flower_rate(db))
    if expected is not None and any(getattr(q, key) != value
                                    for key, value in expected.model_dump(exclude={"source_version", "buyer_id"}).items()):
        raise HTTPException(409, "商品价格或小红花抵扣已变动，请重新确认")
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
    from app.services.promotion import snapshot
    version = snapshot(db, order)
    # A legacy client never saw a source, so only a confirmed quote can be stale.
    if expected is not None and expected.source_version != version:
        raise HTTPException(409, "服务来源已变动，请重新确认")
    product.stock = product.stock - 1
    db.add(order)
    db.flush()
    if q.deduct_flowers:
        apply_delta(db, user, -q.deduct_flowers, "cash_deduct", ref_type="order", ref_id=order.id)
    from app.services.settlements import freeze
    freeze(db, order, product)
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
        if order.status != "pending_payment" and order.status not in ("closed", "cancelled"):
            raise bad_request(ALREADY_PAID)  # paid just before expiry; "order again" would charge twice
        raise bad_request(ORDER_EXPIRED)

    client = pay.pay_client_for(db)
    fresh = order.prepay_id and order.prepay_at and now - aware(order.prepay_at) < PREPAY_REUSE_WINDOW
    if not fresh:
        try:
            prepay_id = client.prepay(
                order.out_trade_no, _description(order.product.name), order.pay_amount, user.openid,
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
    order.transaction_id = transaction_id
    order.paid_at = datetime.now(UTC)
    if order.status != "pending_payment":
        # closed / cancelled: paid after the order was closed, which already gave back the
        # flowers and the stock. Refund the cash only.
        log.warning("order %s (%s) paid while %s; refunding", order.id, order.out_trade_no, order.status)
        return start_refund(db, order, restock=False, return_flowers=False)
    order.status = "pending_shipment"
    from app.services.opc import record_order_commission
    from app.services.promotion import activate_payment
    activate_payment(db, order)
    record_order_commission(db, order)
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
    # Already CLOSED there, or another final state with no money held (REFUND, REVOKED, ...):
    # a close would be rejected, so only close locally.
    if state.state not in CLOSE_LOCALLY_STATES:
        client.close(order.out_trade_no)
    elif state.state != "CLOSED":
        log.warning(
            "order %s (%s) is %s on WeChat (amount %s); closing it locally",
            order.id, order.out_trade_no, state.state, state.amount,
        )
    order.status = "closed"
    order.closed_at = datetime.now(UTC)
    _pay_row(db, order).status = "closed"
    _return_flowers(db, order)
    _restock(db, order)
    db.commit()
    db.refresh(order)
    return order


def _return_flowers(db: Session, order: Order) -> None:
    if order.deduct_flowers:
        user = lock_user(db, order.user_id)  # order → user → product
        apply_delta(db, user, order.deduct_flowers, "refund", ref_type="order", ref_id=order.id)


def _restock(db: Session, order: Order) -> None:
    db.execute(
        update(Product).where(Product.id == order.product_id)
        .values(stock=Product.stock + order.quantity)
        .execution_options(synchronize_session=False)
    )


def cancel_unpaid(db: Session, order: Order) -> Order:
    """The user cancels a `pending_payment` order (locked by the caller). If WeChat says it
    was paid meanwhile, it is marked paid and then refunded in full. Commits."""
    try:
        order = close_order(db, order, pay.pay_client_for(db))
    except PayError:
        log.exception("closing order %s on cancel failed", order.id)
        db.rollback()
        raise pay_unavailable() from None
    except PayAmountMismatch:
        db.refresh(order)
        return order
    if order.status == "pending_shipment":
        order = lock_order(db, order.id)  # mark_paid committed; take the lock again
        if order.status == "pending_shipment":
            # A case may have opened while the newly paid order was unlocked.
            check_clear(db, order)
            return start_refund(db, order, restock=True)
        db.commit()
    return order


def close_expired(
    db: Session, *, user_id: int | None = None, max_orders: int | None = None, reconcile_abnormal: bool = True
) -> int:
    """Close the expired `pending_payment` orders (only `user_id`'s when given, oldest first,
    at most `max_orders`); returns how many were closed. One transaction per order: a failing
    order is rolled back and logged, and the rest still run.

    An order whose pay row is `abnormal` is never closed (left for an operator). With
    `reconcile_abnormal` (the jobs timer) WeChat is asked about it on every run and it is
    marked paid when WeChat reports SUCCESS with the order's amount; any other answer only
    logs a warning. Without it (the lazy close) such orders are not even selected, so they
    cannot use up `max_orders`."""
    if not pay.pay_available():
        return 0
    now = datetime.now(UTC)
    stmt = select(Order.id).where(Order.status == "pending_payment", Order.expire_at <= now)
    if user_id is not None:
        stmt = stmt.where(Order.user_id == user_id)
    if not reconcile_abnormal:
        stmt = stmt.where(~exists().where(
            Payment.order_id == Order.id, Payment.kind == "pay", Payment.out_no == Order.out_trade_no,
            Payment.status == "abnormal",
        ))
    stmt = stmt.order_by(Order.id)
    if max_orders is not None:
        stmt = stmt.limit(max_orders)
    order_ids = db.scalars(stmt).all()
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
                if reconcile_abnormal:
                    _reconcile_abnormal(db, order, client)
                else:
                    db.rollback()  # turned abnormal after it was selected
                continue
            if close_order(db, order, client).status == "closed":
                closed += 1
        except PayAmountMismatch:
            continue  # mark_paid committed the pay row as abnormal and logged it
        except Exception:
            log.exception("closing expired order %s failed", order_id)
            db.rollback()
    return closed


def _reconcile_abnormal(db: Session, order: Order, client: PayClient) -> None:
    """An expired order whose pay row is `abnormal` (e.g. after a foreign-merchant notify):
    mark it paid if WeChat reports SUCCESS with the order's amount, otherwise leave it for an
    operator with a warning (a mismatch was logged as an ERROR when it was first recorded, so
    it is not raised again every minute). The caller holds the order lock."""
    state = client.query(order.out_trade_no)
    if state.state == "SUCCESS" and state.amount == order.pay_amount:
        mark_paid(db, order, state.transaction_id, state.amount, None)
        return
    log.warning(
        "expired order %s (%s) has an abnormal payment (WeChat: %s, amount %s); not closing",
        order.id, order.out_trade_no, state.state, state.amount,
    )
    db.rollback()


# ---------- refunds ----------


def _out_refund_no(order_id: int) -> str:
    # LHR + yyyymmdd + 8-digit order id + 4 random digits = 23 chars (WeChat allows 64).
    return f"LHR{china_day():%Y%m%d}{order_id:08d}{secrets.randbelow(10000):04d}"


def _latest_refund_row(db: Session, order_id: int) -> Payment | None:
    """The order's newest refund row, read fresh (the caller holds the order lock)."""
    return db.scalars(
        select(Payment).where(Payment.order_id == order_id, Payment.kind == "refund")
        .order_by(Payment.id.desc()).limit(1).execution_options(populate_existing=True)
    ).first()


def _refund_row(db: Session, out_refund_no: str) -> Payment:
    """The refund row for `out_refund_no`, read fresh (the caller holds the order lock)."""
    return db.scalars(
        select(Payment).where(Payment.kind == "refund", Payment.out_no == out_refund_no)
        .execution_options(populate_existing=True)
    ).one()


def refund_retryable(row: Payment | None, now: datetime) -> bool:
    """Whether an operator may re-send this refund (the order must also be `refunding`):
    it failed or ended abnormal, or it is stuck (see REFUND_STUCK_AFTER). Mirrored in SQL by
    the admin `refund_abnormal` count."""
    if row is None:
        return False
    if row.status in ("failed", "abnormal"):
        return True
    age = now - aware(row.updated_at)
    if row.status == "pending":
        return age >= REFUND_STUCK_AFTER
    if row.status == "processing":
        return age >= REFUND_PROCESSING_STUCK_AFTER
    return False


def refund_offline_allowed(row: Payment | None) -> bool:
    """Whether an operator may mark this refund as done outside the system (the order must
    also be `refunding`). Never for a refund WeChat may still pay out (pending / processing)."""
    if row is None:
        return False
    # Historical "failed" rows included timeouts. Require a definite rejection.
    return row.status == "abnormal" or (row.status == "failed" and isinstance(row.notify_raw, dict)
                                         and row.notify_raw.get("rejection_code") == "NOT_ENOUGH")


def start_refund(
    db: Session, order: Order, *, restock: bool, return_flowers: bool = True, amount: int | None = None
) -> Order:
    """Refund a paid cash order in full (`amount`: what WeChat received, when that is not the
    order's pay_amount). The caller holds the order lock.

    The order becomes `refunding` and the flowers (and, with `restock`, the stock) go back in
    a committed local transaction before WeChat is asked. A synchronous SUCCESS finishes the
    refund; PROCESSING waits for the refund notify. Only a definite rejection
    allows offline handling. An uncertain request stays pending for same-ID retry.
    Anything else propagates and leaves the row `pending`, which an operator may retry once it
    is stuck (`refund_retryable`)."""
    client = pay.pay_client_for(db)  # off mode fails here, before anything changes
    order_id, out_trade_no = order.id, order.out_trade_no
    from app.models import OrderFinance
    f = db.get(OrderFinance, order.id)
    original = order.pay_amount if amount is None else amount
    amount = original - (f.refunded if f else 0)
    if amount <= 0:
        raise bad_request("订单已退清")
    out_refund_no = _out_refund_no(order_id)
    db.add(Payment(order_id=order_id, kind="refund", out_no=out_refund_no, amount=amount, status="pending"))
    order.status = "refunding"
    if return_flowers:
        _return_flowers(db, order)
    if restock:
        _restock(db, order)
    db.commit()
    return _request_refund(db, client, order_id, out_trade_no, out_refund_no, amount, original)


def _request_refund(
    db: Session, client: PayClient, order_id: int, out_trade_no: str, out_refund_no: str, amount: int, original: int,
    *, prior_uncertain: bool = False,
) -> Order:
    """Ask WeChat for the refund (no lock held) and record a synchronous outcome. Commits.

    Only PayError is caught: anything else may have been raised after WeChat accepted the
    refund, so it must not unlock mark-offline (the row stays `pending`)."""
    try:
        status = (client.refund(out_trade_no, out_refund_no, amount, total=original)
                  if amount != original else client.refund(out_trade_no, out_refund_no, amount))
    except pay.RefundMismatch as exc:
        return _settle_pending_refund(db, order_id, out_refund_no, "mismatch", exc.response)
    except PayError as exc:
        # A timeout, gateway error or unreadable response can follow acceptance.
        rejected = not prior_uncertain and exc.status_code == 403 and exc.code == "NOT_ENOUGH"
        log.exception("refund %s for order %s rejected=%s", out_refund_no, order_id, rejected)
        return _settle_pending_refund(db, order_id, out_refund_no, "failed" if rejected else "pending",
                                      {"rejection_code": exc.code} if rejected else None)
    if status == "PROCESSING":
        return _settle_pending_refund(db, order_id, out_refund_no, "processing")
    if status == "SUCCESS":
        on_refund_result(db, out_refund_no, "SUCCESS", None, None)
    order = db.get(Order, order_id, populate_existing=True)  # a fresh read of the outcome
    db.commit()
    return order


def _settle_pending_refund(db: Session, order_id: int, out_refund_no: str, status: str,
                           raw: dict | None = None) -> Order:
    """Record a synchronous refund outcome under the order lock. Commits."""
    db.rollback()
    order = lock_order(db, order_id)
    row = _refund_row(db, out_refund_no)
    if row.status == "pending":  # a notify or an operator may have settled it meanwhile
        row.status = status
        if status == "mismatch":
            row.notify_raw = raw
            payment_event(db, order, "failed", "退款回执与申请不一致，请核实")
        elif status == "failed":
            row.notify_raw = raw
            payment_event(db, order, "failed")
    db.commit()
    db.refresh(order)
    return order


def on_refund_result(
    db: Session, out_refund_no: str, status: str, refund_id: str | None, raw: dict | None
) -> None:
    """Record WeChat's refund outcome (SUCCESS / ABNORMAL / CLOSED; anything else is still in
    progress). Locks the order; idempotent once the order is `refunded`. Commits."""
    order_id = db.scalar(
        select(Payment.order_id).where(Payment.kind == "refund", Payment.out_no == out_refund_no)
    )
    if order_id is None:
        log.warning("refund result for unknown out_refund_no %s", out_refund_no)
        db.rollback()
        return
    order = lock_order(db, order_id)
    if order.status != "refunding":
        if order.status == "refunded":
            _flag_success_after_offline(db, order, out_refund_no, status, refund_id, raw)
        else:
            log.error("refund result %s %s for order %s in status %s", out_refund_no, status, order.id, order.status)
        db.commit()
        return
    row = _refund_row(db, out_refund_no)
    if status == "SUCCESS" and raw is not None:
        # Earlier partial refunds reduce this leg, not the original transaction total.
        total = order.pay_amount if order.paid_at else row.amount
        if (not pay.refund_matches(raw, order.out_trade_no, out_refund_no, row.amount, total)
                or (order.transaction_id and raw.get("transaction_id") != order.transaction_id)):
            log.error("refund %s does not match order %s", out_refund_no, order.id)
            status = "mismatch"
    if row.status == "mismatch" and status != "SUCCESS":
        # Only a matching confirmation may clear a disputed success.
        db.commit()
        return
    if status == "SUCCESS":
        order.status = "refunded"
        order.refunded_at = datetime.now(UTC)
        row.status = "success"
        from app.services.opc import reverse_order_commission
        reverse_order_commission(db, order, refund_amount=row.amount)
        payment_event(db, order, "refunded")
    elif status == "mismatch":
        row.status = "mismatch"
        payment_event(db, order, "failed", "退款回执与申请不一致，请核实")
    elif status in ("ABNORMAL", "CLOSED"):
        log.error("refund %s for order %s ended %s", out_refund_no, order.id, status)
        row.status = "abnormal"
        payment_event(db, order, "failed")
    else:
        db.commit()
        return
    if refund_id:
        row.wx_id = refund_id
    if raw is not None:
        row.notify_raw = raw
    db.commit()


def _flag_success_after_offline(
    db: Session, order: Order, out_refund_no: str, status: str, refund_id: str | None, raw: dict | None
) -> None:
    """WeChat reports a refund SUCCESS for an order an operator already marked as refunded
    offline: the customer may have been paid twice. Log it and keep the evidence on the row."""
    row = _refund_row(db, out_refund_no)
    marked = row.notify_raw if isinstance(row.notify_raw, dict) else {}
    if status != "SUCCESS" or not marked.get("offline"):
        return
    log.error(
        "refund %s for order %s succeeded on WeChat after it was marked refunded offline: possible double refund",
        out_refund_no, order.id,
    )
    row.notify_raw = {**marked, "wechat_after_offline": raw if raw is not None else {"refund_status": status}}
    if refund_id:
        row.wx_id = refund_id


def refund_order(db: Session, order_id: int) -> Order:
    """An operator refunds a paid cash order in full; stock goes back only before shipping.
    Also the way out for a `pending_payment` order whose payment is `abnormal` (see
    `_refund_abnormal_payment`)."""
    order = lock_order(db, order_id)
    check_clear(db, order)
    if order.is_cash and order.status in ("pending_payment", "closed") and _pay_row(db, order).status == "abnormal":
        return _refund_abnormal_payment(db, order)
    if not order.is_cash or order.status not in REFUNDABLE_STATUSES:
        raise bad_request(NOT_REFUNDABLE)
    return start_refund(db, order, restock=order.status == "pending_shipment")


def _refund_abnormal_payment(db: Session, order: Order) -> Order:
    """WeChat took a payment for this order that was recorded `abnormal` (e.g. a different
    amount). Refund what WeChat received. Release flowers and stock only if
    this order was still pending when the payment arrived. A failed refund is
    retried or marked offline like any other. The pay row stays `abnormal` as the evidence.
    Refused unless WeChat reports the order paid. The caller holds the order lock."""
    client = pay.pay_client_for(db)
    try:
        state = client.query(order.out_trade_no)
    except PayError:
        log.exception("pay query failed for order %s", order.id)
        db.rollback()
        raise pay_unavailable() from None
    if state.state != "SUCCESS" or not state.amount or state.amount <= 0:
        raise bad_request(NOT_REFUNDABLE)
    log.warning(
        "refunding abnormal payment on order %s (%s): order asked %s, WeChat received %s",
        order.id, order.out_trade_no, order.pay_amount, state.amount,
    )
    # A closed order already released its stock and flowers during closure.
    held = order.status == "pending_payment"
    return start_refund(db, order, restock=held, return_flowers=held, amount=state.amount)


def retry_refund(db: Session, order_id: int) -> Order:
    """Ask WeChat again for a refund that failed, ended abnormal or is stuck, with the same
    out_refund_no (WeChat treats it as the same refund, so it cannot pay out twice)."""
    order = lock_order(db, order_id)
    now = datetime.now(UTC)
    row = _latest_refund_row(db, order.id) if order.status == "refunding" else None
    if not refund_retryable(row, now):
        raise bad_request(NOT_RETRYABLE)
    client = pay.pay_client_for(db)
    payment_event(db, order, "refunding", "重新发起退款")
    prior_uncertain = not refund_offline_allowed(row)
    row.status = "pending"  # a concurrent retry now sees it in flight
    row.updated_at = now  # restart the stuck clock even when it was `pending` already
    order_id, out_trade_no, out_refund_no, amount = order.id, order.out_trade_no, row.out_no, row.amount
    from app.models import OrderFinance
    f = db.get(OrderFinance, order.id)
    original = amount + (f.refunded if f else 0)
    db.commit()
    return _request_refund(db, client, order_id, out_trade_no, out_refund_no, amount, original,
                           prior_uncertain=prior_uncertain)


def resolve_refund_mismatch(db: Session, order_id: int, amount: int, note: str) -> Order:
    """An operator verified on the merchant platform that the customer received the whole
    outstanding balance. Book it once. The original receipt stays on the row as evidence."""
    order = lock_order(db, order_id)
    row = _latest_refund_row(db, order.id) if order.status == "refunding" else None
    if row is None or row.status != "mismatch":
        raise bad_request("仅回执不符的退款可核实关闭")
    from app.models import OrderFinance
    f = db.get(OrderFinance, order.id)
    due = (order.pay_amount if order.paid_at else row.amount) - (f.refunded if f else 0)
    if amount != due:
        # The order is closed as refunded, so the customer must have the whole balance.
        # A shortfall is refunded on the merchant platform first, then verified here.
        raise bad_request(f"应退余额为 {due / 100:.2f} 元。实际退款不足时，请先在商户平台补退差额后再核实")
    evidence = row.notify_raw if isinstance(row.notify_raw, dict) else {}
    row.status = "success"
    row.notify_raw = {**evidence, "resolved": {"amount": amount, "note": note,
                                               "at": datetime.now(UTC).isoformat()}}
    payment_event(db, order, "refunded", f"退款回执已人工核实：{note}")
    order.status = "refunded"
    order.refunded_at = datetime.now(UTC)
    from app.services.opc import reverse_order_commission
    reverse_order_commission(db, order, reason=f"退款回执核实：{note}", refund_amount=amount)
    db.commit()
    db.refresh(order)
    return order


def mark_refund_offline(db: Session, order_id: int, note: str) -> Order:
    """An operator refunded the order outside this system (merchant platform, offline).
    Only for a refund that failed or ended abnormal: one still in flight on WeChat's side
    could otherwise pay the customer twice. Flowers and stock went back when the refund
    started; they are not touched again."""
    order = lock_order(db, order_id)
    row = _latest_refund_row(db, order.id) if order.status == "refunding" else None
    if not refund_offline_allowed(row):
        raise bad_request(NOT_MARKABLE_OFFLINE)
    row.status = "success"
    row.notify_raw = {"offline": True, "note": note}
    payment_event(db, order, "refunded", "线下退款已核实")
    order.status = "refunded"
    order.refunded_at = datetime.now(UTC)
    from app.services.opc import reverse_order_commission
    reverse_order_commission(db, order, reason=f"线下退款冲正：{note}" if note else "线下退款冲正",
                             refund_amount=row.amount)
    db.commit()
    db.refresh(order)
    return order
