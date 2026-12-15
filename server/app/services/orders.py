from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import bad_request, not_found
from app.models import Order, Product, RedemptionSelection, User
from app.schemas import Address, OrderIn
from app.services.after_sales import check_clear
from app.services.ledger import INSUFFICIENT_BALANCE, apply_delta, lock_user

ORDER_NOT_FOUND = "订单不存在"
PRODUCT_NOT_FOUND = "商品不存在"
ADDRESS_REQUIRED = "请填写收货地址（收货人、手机号、详细地址）"
OUT_OF_STOCK = "库存不足"
DEBT_PENDING = "账户有待处理的小红花欠款"
MIN_QTY, MAX_QTY = 1, 99


def address_complete(addr: Address | None) -> bool:
    return bool(addr and addr.name.strip() and addr.phone.strip() and addr.detail.strip())


def create_order(db: Session, user: User, data: OrderIn) -> Order:
    # Lock order: user row first, then product row (same as cancel_order).
    locked = lock_user(db, user.id)
    product = db.scalars(
        select(Product).where(Product.id == data.product_id, Product.active.is_(True))
        .with_for_update(key_share=True).execution_options(populate_existing=True)
    ).one_or_none()
    if product is None:
        raise not_found(PRODUCT_NOT_FOUND)
    from app.services.storefront import require_enabled
    require_enabled(db, product)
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

        return create_cash_order(db, locked, product, data.address, data.quantity, data.use_flowers)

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
    apply_delta(db, locked, -total, "redeem", ref_type="order", ref_id=order.id)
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


def confirm_receipt(db: Session, user: User, order_id: int) -> Order:
    """用户确认收货：已发货订单转为已完成."""
    order = lock_order(db, order_id)
    if order.user_id != user.id:
        raise not_found(ORDER_NOT_FOUND)
    check_clear(db, order)
    if order.status != "shipped":
        raise bad_request("只有已发货的订单可以确认收货")
    order.status = "completed"
    order.completed_at = datetime.now(UTC)
    db.commit()
    db.refresh(order)
    return order
