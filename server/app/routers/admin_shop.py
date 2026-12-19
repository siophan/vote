"""Operator APIs for the cash mall: refunds (spec §3 运营端)."""

from hashlib import sha256
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from sqlalchemy import select

from app.services import after_sales, storefront
from app.services.images import encode_image, write_image
from app.deps import DB, CurrentAdmin, get_current_admin
from app.config import UPLOADS_DIR
from app.models import Product, RedemptionSelection, User
from app.routers.admin import PG, _like, _page, order_admin_out
from app.schemas import (
    OrderAdminOut,
    Page,
    ProductAdminIn,
    ProductAdminOut,
    ProductAdminPatch,
    RefundMismatchIn,
    RefundOfflineIn,
    SettingsIn,
    SettingsOut,
)
from app.services.payments import mark_refund_offline, refund_order, resolve_refund_mismatch, retry_refund
from app.services.presenters import store_product_out
from app.services.pricing import get_flower_rate, set_flower_rate
from app.services.products import create_product, update_product

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(get_current_admin)])


@router.post("/orders/{order_id}/after-sale")
def handle_sale(order_id: int, data: after_sales.Decision, db: DB, admin: CurrentAdmin):
    return after_sales.review(db, admin, order_id, data)


@router.post("/orders/{order_id}/refund", response_model=OrderAdminOut)
def admin_refund(order_id: int, db: DB) -> OrderAdminOut:
    return order_admin_out(refund_order(db, order_id))


@router.post("/orders/{order_id}/refund/retry", response_model=OrderAdminOut)
def admin_refund_retry(order_id: int, db: DB) -> OrderAdminOut:
    return order_admin_out(retry_refund(db, order_id))


@router.post("/orders/{order_id}/refund/mark-offline", response_model=OrderAdminOut)
def admin_refund_mark_offline(order_id: int, data: RefundOfflineIn, db: DB) -> OrderAdminOut:
    return order_admin_out(mark_refund_offline(db, order_id, data.note))


@router.post("/orders/{order_id}/refund/resolve-mismatch", response_model=OrderAdminOut)
def admin_refund_resolve_mismatch(order_id: int, data: RefundMismatchIn, db: DB, actor: CurrentAdmin) -> OrderAdminOut:
    # Booking a disputed refund amount is a finance decision.
    if actor.role != "admin":
        raise HTTPException(403, "仅管理员可核实退款回执")
    return order_admin_out(resolve_refund_mismatch(db, order_id, data.amount, data.note))


@router.get("/selections")
def selections(db: DB, pg: PG):
    stmt = (select(RedemptionSelection, User.nickname, Product.name, Product.stock, Product.active)
            .select_from(RedemptionSelection).join(User).join(Product))
    rows = db.execute(stmt.order_by(RedemptionSelection.user_id, RedemptionSelection.product_id)
                      .offset(pg.offset).limit(pg.page_size + 1)).all()
    return {"items":[dict(user_id=s.user_id, product_id=s.product_id, nickname=n, product=p, stock=q, active=a)
                     for s,n,p,q,a in rows[:pg.page_size]], "more":len(rows)>pg.page_size}


# ---------- products ----------


@router.post("/products/image")
def upload_product_image(file: UploadFile, db: DB) -> dict[str, str]:
    return save_image(file, db, "products")


@router.post("/media/{scope}")
def upload_media(scope: Literal["events", "submissions", "content", "services", "support"], file: UploadFile, db: DB):
    return save_image(file, db, scope)


def save_image(file, db, folder_name):
    content = encode_image(file.file, lossless=folder_name == "support")
    name = sha256(content).hexdigest() + ".webp"
    target = UPLOADS_DIR / folder_name / name
    if not target.exists():
        write_image(target, content)
    db.commit()
    return {"image": f"upload:{folder_name}/{name}"}


def product_admin_out(p: Product, cfg=None) -> ProductAdminOut:
    return ProductAdminOut(
        **store_product_out(p, storefront.category_for(cfg, p) if cfg else p.category).model_dump(),
        active=p.active,
        sort_order=p.sort_order,
        image=p.image,
        cost_cents=p.cost_cents,
        shipping_cost_cents=p.shipping_cost_cents,
        buyer_shipping_cents=p.buyer_shipping_cents,
    )


@router.get("/products", response_model=Page[ProductAdminOut])
def admin_products(db: DB, pg: PG, q: str = "", mode: Literal["cash", "flower", "exchange", "charity"] | None = None) -> Page[ProductAdminOut]:
    stmt = select(Product)
    if mode == "charity":
        stmt = stmt.where(Product.kind == "charity")
    elif mode == "exchange":
        stmt = stmt.where(Product.kind == "goods", Product.cash_price == 0)
    elif mode:
        stmt = stmt.where(Product.cash_price > 0 if mode == "cash" else Product.cash_price == 0)
    q = q.strip()
    if q:
        stmt = stmt.where(Product.name.ilike(_like(q), escape="\\"))
    products, total = _page(db, stmt, pg, Product.sort_order, Product.id)
    cfg = storefront.config(db)
    return Page(items=[product_admin_out(p, cfg) for p in products], total=total)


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
