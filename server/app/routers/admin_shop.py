"""Operator APIs for the cash mall: refunds (spec §3 运营端)."""

from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.deps import DB, get_current_admin
from app.models import Product
from app.routers.admin import PG, _like, _page, order_admin_out
from app.schemas import (
    OrderAdminOut,
    Page,
    ProductAdminIn,
    ProductAdminOut,
    ProductAdminPatch,
    RefundOfflineIn,
    SettingsIn,
    SettingsOut,
)
from app.services.payments import mark_refund_offline, refund_order, retry_refund
from app.services.presenters import product_out
from app.services.pricing import get_flower_rate, set_flower_rate
from app.services.products import create_product, update_product

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(get_current_admin)])


@router.post("/orders/{order_id}/refund", response_model=OrderAdminOut)
def admin_refund(order_id: int, db: DB) -> OrderAdminOut:
    return order_admin_out(refund_order(db, order_id))


@router.post("/orders/{order_id}/refund/retry", response_model=OrderAdminOut)
def admin_refund_retry(order_id: int, db: DB) -> OrderAdminOut:
    return order_admin_out(retry_refund(db, order_id))


@router.post("/orders/{order_id}/refund/mark-offline", response_model=OrderAdminOut)
def admin_refund_mark_offline(order_id: int, data: RefundOfflineIn, db: DB) -> OrderAdminOut:
    return order_admin_out(mark_refund_offline(db, order_id, data.note))


# ---------- products ----------


def product_admin_out(p: Product) -> ProductAdminOut:
    return ProductAdminOut(**product_out(p).model_dump(), active=p.active, sort_order=p.sort_order, image=p.image)


@router.get("/products", response_model=Page[ProductAdminOut])
def admin_products(db: DB, pg: PG, q: str = "") -> Page[ProductAdminOut]:
    stmt = select(Product)
    q = q.strip()
    if q:
        stmt = stmt.where(Product.name.ilike(_like(q), escape="\\"))
    products, total = _page(db, stmt, pg, Product.sort_order, Product.id)
    return Page(items=[product_admin_out(p) for p in products], total=total)


@router.post("/products", response_model=ProductAdminOut)
def admin_create_product(data: ProductAdminIn, db: DB) -> ProductAdminOut:
    return product_admin_out(create_product(db, data))


@router.patch("/products/{product_id}", response_model=ProductAdminOut)
def admin_patch_product(product_id: int, data: ProductAdminPatch, db: DB) -> ProductAdminOut:
    return product_admin_out(update_product(db, product_id, data))


# ---------- settings ----------


@router.get("/settings", response_model=SettingsOut)
def admin_get_settings(db: DB) -> SettingsOut:
    return SettingsOut(flower_rate=get_flower_rate(db))


@router.put("/settings", response_model=SettingsOut)
def admin_put_settings(data: SettingsIn, db: DB) -> SettingsOut:
    rate = set_flower_rate(db, data.flower_rate)
    db.commit()
    return SettingsOut(flower_rate=rate)
