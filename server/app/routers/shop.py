from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import delete, select

from app.deps import DB, CurrentUser
from app.models import Product, PromotionSource, RedemptionSelection, utcnow
from app.errors import bad_request, not_found
from app.services.common import insert_ignore
from app.services.ledger import INSUFFICIENT_BALANCE, lock_user
from app.schemas import OrderIn, OrderOut, PayParams, ProductOut, StoreProductOut, QuoteIn, QuoteOut, ShopConfigOut
from app.services import after_sales, storefront as store
from app.services.orders import cancel_order, confirm_receipt, create_order
from app.services.payments import request_pay_params, sync_order
from app.services.presenters import order_out, product_out, store_product_out
from app.services.promotion import checkout_source
from app.services.pricing import cash_pay_enabled, get_flower_rate, quote, require_cash_pay

router = APIRouter(tags=["shop"])


@router.get("/products", response_model=list[StoreProductOut | ProductOut])
def list_products(
    db: DB, category: str | None = None, featured: Annotated[bool, Query()] = False,
    storefront: bool = False, charity: bool = False,
) -> list[ProductOut]:
    stmt = select(Product).where(Product.active.is_(True))
    if charity:
        stmt = stmt.where(Product.kind == "charity")
    if storefront:
        stmt = stmt.where(Product.storefront.is_(True))
    if category and category != "全部":
        stmt = stmt.where(Product.category == category)
    if featured:
        stmt = stmt.where(Product.featured.is_(True))
    products = db.scalars(stmt.order_by(Product.sort_order, Product.id)).all()
    cfg = store.config(db)
    visible = [p for p in products if store.enabled(cfg, p)]
    if storefront:
        return [store_product_out(p, store.category_for(cfg, p)) for p in visible]
    return [product_out(p) for p in visible]


@router.post("/orders", response_model=OrderOut)
def post_order(data: OrderIn, db: DB, user: CurrentUser) -> OrderOut:
    return order_out(create_order(db, user, data))


@router.get("/shop/redemptions", response_model=list[ProductOut])
def redemptions(db: DB, user: CurrentUser):
    if not store.config(db)["flower_enabled"]:
        return []
    products = db.scalars(select(Product).join(RedemptionSelection)
                          .where(RedemptionSelection.user_id == user.id, Product.active.is_(True),
                                 Product.storefront.is_(True), Product.cash_price == 0)
                          .order_by(Product.sort_order, Product.id))
    return [product_out(p) for p in products]


@router.put("/shop/redemptions/{product_id}")
def select_redemption(product_id: int, db: DB, user: CurrentUser):
    account = lock_user(db, user.id)
    product = db.get(Product, product_id)
    if not product or not product.active or not product.storefront or product.cash_price or product.kind != "goods":
        raise not_found("兑换商品不存在")
    store.require_enabled(db, product)
    if product.stock <= 0:
        raise bad_request("库存不足")
    if product.price > account.flower_balance:
        raise bad_request(INSUFFICIENT_BALANCE)
    db.execute(insert_ignore(db, RedemptionSelection).values(user_id=user.id, product_id=product_id)
               .on_conflict_do_nothing(index_elements=["user_id", "product_id"]))
    db.commit()
    return {"selected": True}


@router.delete("/shop/redemptions/{product_id}")
def remove_redemption(product_id: int, db: DB, user: CurrentUser):
    lock_user(db, user.id)
    db.execute(delete(RedemptionSelection).where(RedemptionSelection.user_id == user.id,
                                                 RedemptionSelection.product_id == product_id))
    db.commit()
    return {"selected": False}


@router.post("/orders/{order_id}/after-sale")
def apply_after_sale(order_id: int, data: after_sales.Apply, db: DB, user: CurrentUser):
    return after_sales.apply(db, user, order_id, data)


@router.post("/orders/{order_id}/cancel", response_model=OrderOut)
def post_cancel(order_id: int, db: DB, user: CurrentUser) -> OrderOut:
    return order_out(cancel_order(db, user, order_id))


@router.post("/orders/{order_id}/confirm", response_model=OrderOut)
def post_confirm(order_id: int, db: DB, user: CurrentUser) -> OrderOut:
    return order_out(confirm_receipt(db, user, order_id))


@router.post("/orders/{order_id}/pay", response_model=PayParams)
def post_pay(order_id: int, db: DB, user: CurrentUser) -> PayParams:
    return request_pay_params(db, user, order_id)


@router.post("/orders/{order_id}/sync", response_model=OrderOut)
def post_sync(order_id: int, db: DB, user: CurrentUser) -> OrderOut:
    return order_out(sync_order(db, user, order_id))


@router.get("/shop/config", response_model=ShopConfigOut)
def shop_config(db: DB) -> ShopConfigOut:
    return ShopConfigOut(flower_rate=get_flower_rate(db), cash_pay_enabled=cash_pay_enabled())


@router.post("/orders/quote", response_model=QuoteOut, response_model_exclude_none=True)
def post_quote(data: QuoteIn, db: DB, user: CurrentUser) -> QuoteOut:
    require_cash_pay()
    product = db.get(Product, data.product_id)
    if product is None or not product.active or product.cash_price <= 0:
        raise not_found("商品不存在")
    store.require_enabled(db, product)
    q = quote(product, user.flower_balance, data.use_flowers, get_flower_rate(db))

    source = db.get(PromotionSource, user.id)
    owner, version = checkout_source(db, user.id, utcnow())
    pending = owner.name if owner and source and owner.id == source.promoter_id else None
    return QuoteOut(**asdict(q), buyer_id=user.id, pending_promoter=pending, source_version=version,
                    buyer_shipping_cents=product.buyer_shipping_cents or None)
