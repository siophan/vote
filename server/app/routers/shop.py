from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.deps import DB, CurrentUser
from app.models import Product
from app.errors import not_found
from app.schemas import OrderIn, OrderOut, PayParams, ProductOut, QuoteIn, QuoteOut, ShopConfigOut
from app.services.orders import cancel_order, create_order
from app.services.payments import request_pay_params, sync_order
from app.services.presenters import order_out, product_out
from app.services.pricing import cash_pay_enabled, get_flower_rate, quote, require_cash_pay

router = APIRouter(tags=["shop"])


@router.get("/products", response_model=list[ProductOut])
def list_products(
    db: DB, category: str | None = None, featured: Annotated[bool, Query()] = False
) -> list[ProductOut]:
    stmt = select(Product).where(Product.active.is_(True))
    if category and category != "全部":
        stmt = stmt.where(Product.category == category)
    if featured:
        stmt = stmt.where(Product.featured.is_(True))
    if not cash_pay_enabled():
        stmt = stmt.where(Product.cash_price == 0)
    products = db.scalars(stmt.order_by(Product.sort_order, Product.id)).all()
    return [product_out(p) for p in products]


@router.post("/orders", response_model=OrderOut)
def post_order(data: OrderIn, db: DB, user: CurrentUser) -> OrderOut:
    return order_out(create_order(db, user, data))


@router.post("/orders/{order_id}/cancel", response_model=OrderOut)
def post_cancel(order_id: int, db: DB, user: CurrentUser) -> OrderOut:
    return order_out(cancel_order(db, user, order_id))


@router.post("/orders/{order_id}/pay", response_model=PayParams)
def post_pay(order_id: int, db: DB, user: CurrentUser) -> PayParams:
    return request_pay_params(db, user, order_id)


@router.post("/orders/{order_id}/sync", response_model=OrderOut)
def post_sync(order_id: int, db: DB, user: CurrentUser) -> OrderOut:
    return order_out(sync_order(db, user, order_id))


@router.get("/shop/config", response_model=ShopConfigOut)
def shop_config(db: DB) -> ShopConfigOut:
    return ShopConfigOut(flower_rate=get_flower_rate(db))


@router.post("/orders/quote", response_model=QuoteOut)
def post_quote(data: QuoteIn, db: DB, user: CurrentUser) -> QuoteOut:
    require_cash_pay()
    product = db.get(Product, data.product_id)
    if product is None or not product.active or product.cash_price <= 0:
        raise not_found("商品不存在")
    q = quote(product, user.flower_balance, data.use_flowers, get_flower_rate(db))
    return QuoteOut(**asdict(q))
