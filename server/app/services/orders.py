import logging
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import bad_request, not_found
from app.models import FlowerLedger, Order, Product, RedemptionSelection, User
from app.schemas import Address, OrderIn
from app.services.after_sales import check_clear, has_pending_case
from app.services.ledger import INSUFFICIENT_BALANCE, apply_delta, lock_user

ORDER_NOT_FOUND = "订单不存在"
PRODUCT_NOT_FOUND = "商品不存在"
ADDRESS_REQUIRED = "请填写收货地址（收货人、手机号、详细地址）"
OUT_OF_STOCK = "库存不足"
DEBT_PENDING = "账户有待处理的小红花欠款"
MIN_QTY, MAX_QTY = 1, 99
AUTO_CONFIRM_DAYS = 10  # 发货后多少天未确认收货即自动确认

log = logging.getLogger(__name__)


def address_complete(addr: Address | None) -> bool:
    return bool(addr and addr.name.strip() and addr.phone.strip() and addr.detail.strip())


def create_order(db: Session, user: User, data: OrderIn) -> Order:
    # Lock order: user row first, then product row (same as cancel_order).
    locked = lock_user(db, user.id)
    # Account deletion may have committed after authentication but before this lock.
    if locked.deleted_at is not None:
        raise HTTPException(status_code=401, detail="请先登录")
    # Serialize retries on the account, then resolve the original debit even if sold out.
    idem_key = None
    if data.request_id:
        idem_key = f"charity:{locked.id}:{data.request_id}"
        previous = db.scalar(select(FlowerLedger.ref_id).where(
            FlowerLedger.idem_key == idem_key, FlowerLedger.user_id == locked.id,
            FlowerLedger.ref_type == "order", FlowerLedger.reason == "redeem"))
        if previous is not None:
            order = db.get(Order, previous)
            if (order and order.user_id == locked.id and order.product_id == data.product_id
                    and order.quantity == data.quantity and order.unit_price == data.expected_price
                    and not data.from_selection and data.expected_quote is None):
                return order
            raise bad_request("该确认编号已经使用，请重新确认")
    product = db.scalars(
        select(Product).where(Product.id == data.product_id, Product.active.is_(True))
        .with_for_update(key_share=True).execution_options(populate_existing=True)
    ).one_or_none()
    if product is None:
        raise not_found(PRODUCT_NOT_FOUND)
    from app.services.storefront import require_enabled
    require_enabled(db, product)
    if data.expected_quote is not None and not product.cash_price:
        raise HTTPException(409, "商品结算方式已变更，请重新选择")
    if idem_key and (product.kind != "charity" or product.cash_price):
        raise HTTPException(409, "公益项目已变更，请重新选择")
    if product.kind == "charity" and not product.cash_price:
        legacy = idem_key is None and data.expected_price is None  # a build from before confirmation
        if legacy and not get_settings().LEGACY_ORDER_CLIENTS:
            raise bad_request("请更新小程序后重新确认公益支持")
        if not legacy and (idem_key is None or data.expected_price is None):
            raise bad_request("请更新小程序后重新确认公益支持")
        if not legacy and data.expected_price != product.price:
            raise HTTPException(409, "公益支持所需小红花已变动，请重新确认")
    if data.from_selection:
        selected = db.get(RedemptionSelection, (locked.id, product.id))
        if not selected or product.cash_price or not product.storefront or product.kind != "goods" or data.quantity != 1:
            raise bad_request("请重新查看兑换清单")
        if data.expected_price != product.price:
            raise bad_request("兑换价格已变动，请重新确认")
        db.delete(selected)  # Commits together with the order, stock and balance.
    if product.cash_price > 0:
        # Cash orders are allowed with flower debt: the balance is then 0, so they pay full cash.
        from app.services.payments import create_cash_order  # payments imports this module

        return create_cash_order(db, locked, product, data.address, data.quantity, data.use_flowers,
                                 data.expected_quote)

    if not (MIN_QTY <= data.quantity <= MAX_QTY):
        raise bad_request("兑换数量需在 1–99 之间")
    if locked.flower_debt > 0:
        raise bad_request(DEBT_PENDING)
    if product.kind == "goods" and not address_complete(data.address):
        raise bad_request(ADDRESS_REQUIRED)
    if product.stock < data.quantity:
        raise bad_request(OUT_OF_STOCK)

    total = product.price * data.quantity
    if locked.flower_balance < total:
        raise bad_request(INSUFFICIENT_BALANCE)

    is_goods = product.kind == "goods"
    product.stock = product.stock - data.quantity
    order = Order(
        user_id=user.id,
        product_id=product.id,
        quantity=data.quantity,
        unit_price=product.price,
        total_price=total,
        status="pending_shipment" if is_goods else "completed",
        address=data.address.model_dump() if (is_goods and data.address) else None,
    )
    db.add(order)
    db.flush()
    apply_delta(db, locked, -total, "redeem", ref_type="order", ref_id=order.id, idem_key=idem_key)
    db.commit()
    db.refresh(order)
    return order


def lock_order(db: Session, order_id: int) -> Order:
    order = db.scalars(
        select(Order).where(Order.id == order_id)
        .with_for_update(of=Order).execution_options(populate_existing=True)
    ).unique().one_or_none()
    if order is None:
        raise not_found(ORDER_NOT_FOUND)
    return order


def cancel_order(db: Session, user: User, order_id: int) -> Order:
    order = lock_order(db, order_id)
    if order.user_id != user.id:
        raise not_found(ORDER_NOT_FOUND)
    check_clear(db, order)
    if order.status == "pending_payment":
        from app.services.payments import cancel_unpaid  # payments imports this module

        return cancel_unpaid(db, order)
    if order.status != "pending_shipment":
        raise bad_request("只有待发货的订单可以取消")
    if order.is_cash:
        from app.services.payments import start_refund

        return start_refund(db, order, restock=True)
    return return_redemption(db, order, cancelled=True)


def return_redemption(db: Session, order: Order, *, cancelled: bool) -> Order:
    from app.services.payments import _restock
    locked = lock_user(db, order.user_id)
    apply_delta(db, locked, order.total_price, "refund", ref_type="order", ref_id=order.id)
    if order.status == "pending_shipment":
        _restock(db, order)
    if cancelled:
        order.status = "cancelled"
        order.cancelled_at = datetime.now(UTC)
    else:
        order.status = "refunded"
        order.refunded_at = datetime.now(UTC)
    db.commit()
    db.refresh(order)
    db.refresh(order.product)
    return order


def _complete(order: Order, now: datetime | None = None) -> None:
    """确认收货（用户手动或到期自动）：已发货 -> 已完成。调用方持有订单锁并已检查售后。"""
    order.status = "completed"
    order.completed_at = now or datetime.now(UTC)


def confirm_receipt(db: Session, user: User, order_id: int) -> Order:
    """用户确认收货：已发货订单转为已完成."""
    order = lock_order(db, order_id)
    if order.user_id != user.id:
        raise not_found(ORDER_NOT_FOUND)
    check_clear(db, order)
    if order.status != "shipped":
        raise bad_request("只有已发货的订单可以确认收货")
    _complete(order)
    db.commit()
    db.refresh(order)
    return order


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def auto_confirm_shipped(db: Session, now: datetime | None = None) -> int:
    """发货满 AUTO_CONFIRM_DAYS 天仍未确认收货的订单自动确认收货（与用户确认同一路径），
    有售后申请在处理中的跳过。返回确认的单数。

    一单一个事务：先锁订单再重查状态、发货时间和售后，与用户确认、售后、退款等路径
    串行；并发重复运行时后到者看到已完成，原样跳过。某单出错只回滚该单并记日志。"""
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(days=AUTO_CONFIRM_DAYS)
    shipped_time = func.coalesce(Order.shipped_at, Order.created_at)  # shipped_at 发货时必写，仅容错
    order_ids = db.scalars(
        select(Order.id).where(Order.status == "shipped", shipped_time <= cutoff).order_by(Order.id)
    ).all()
    db.rollback()  # end the read; each order gets its own transaction
    confirmed = 0
    for order_id in order_ids:
        try:
            order = lock_order(db, order_id)
            shipped_at = order.shipped_at or order.created_at
            if (order.status != "shipped" or shipped_at is None or _aware(shipped_at) > cutoff
                    or has_pending_case(db, order)):
                db.rollback()
                continue
            _complete(order, now)
            db.commit()
            confirmed += 1
        except Exception:
            log.exception("auto-confirming order %s failed", order_id)
            db.rollback()
    return confirmed
