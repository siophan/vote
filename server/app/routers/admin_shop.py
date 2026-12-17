"""Operator APIs for the cash mall: refunds (spec §3 运营端)."""

from hashlib import sha256
from io import BytesIO
from tempfile import NamedTemporaryFile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, UploadFile
from PIL import Image, ImageOps
from sqlalchemy import select

from app.services import after_sales, storefront
from app.deps import DB, CurrentAdmin, get_current_admin
from app.config import UPLOADS_DIR
from app.errors import bad_request
from app.models import Product, RedemptionSelection, User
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
    limit = 8 * 1024 * 1024
    raw = file.file.read(limit + 1)
    if len(raw) > limit:
        raise bad_request("图片不能超过 8 MB")
    try:
        with Image.open(BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as image:
            if image.width * image.height > 24_000_000:
                raise bad_request("图片不能超过 2400 万像素")
            image.thumbnail((1600, 1600))
            normalized = ImageOps.exif_transpose(image).convert("RGBA")
            encoded = BytesIO()
            normalized.save(encoded, format="WEBP", lossless=folder_name=="support", quality=85, exif=b"", icc_profile=b"")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise bad_request("请选择有效的 JPG、PNG 或 WebP 图片") from None
    content = encoded.getvalue()
    name = sha256(content).hexdigest() + ".webp"
    folder = UPLOADS_DIR / folder_name
    folder.mkdir(exist_ok=True, parents=True)
    target = folder / name
    if not target.exists():
        with NamedTemporaryFile(dir=folder, delete=False) as tmp:
            temp_path = Path(tmp.name)
        try:
            temp_path.write_bytes(content)
            temp_path.chmod(0o644)
            temp_path.replace(target)
        finally:
            temp_path.unlink(missing_ok=True)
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
