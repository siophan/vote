"""Admin product management with cash-product rules (cents; see spec §商品)."""

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import bad_request, not_found
from app.models import Order, Product
from app.schemas import ProductAdminIn, ProductAdminPatch
from app.services.pricing import STOREFRONT_DEDUCT_PERCENT

BAD_PRICE = "商品价格设置不正确"
BAD_KIND = "商品类型不正确"
KINDS = frozenset({"goods", "charity"})


def validate_product(fields: dict) -> None:
    """`fields` is the full merged product state. Raises 400 on a rule violation."""
    if fields["kind"] not in KINDS:
        raise bad_request(BAD_KIND)
    price, cash, cap = fields["price"], fields["cash_price"], fields["max_deduct_cash"]
    if not cash and fields.get("buyer_shipping_cents"):
        raise bad_request("纯花兑换商品不能收取现金运费")
    if cash + (fields.get("buyer_shipping_cents") or 0) > 2147483647:
        raise bad_request(BAD_PRICE)
    if cash and fields.get("list_price") and fields["list_price"] <= cash:
        raise bad_request("划线价须高于现金售价")
    if fields.get("storefront"):
        if fields["kind"] != "goods":
            raise bad_request("商城展示位仅适用于实物商品")
        if cap > cash * STOREFRONT_DEDUCT_PERCENT // 100:
            raise bad_request("龄花优选的抵扣上限不能超过售价的 20%")
    if cash > 0:  # cash product
        if fields["kind"] != "goods" or price != 0:
            raise bad_request(BAD_PRICE)
        if cap < 0:
            raise bad_request(BAD_PRICE)
        if cap >= cash:
            raise bad_request("抵扣上限必须小于现金价")
    elif cap != 0 or price <= 0:  # flower-only product
        raise bad_request(BAD_PRICE)


def _normalize_image(image: str) -> str:
    image = image.strip()
    base = get_settings().ASSET_BASE_URL
    return image[len(base):] if image.startswith(base) else image


def _ensure_name_free(db: Session, name: str, exclude_id: int | None = None) -> None:
    stmt = select(Product.id).where(Product.name == name)
    if exclude_id is not None:
        stmt = stmt.where(Product.id != exclude_id)
    if db.scalar(stmt) is not None:
        raise bad_request("商品名称已存在")


def _commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError:  # lost a race on the unique name
        db.rollback()
        raise bad_request("商品名称已存在") from None


def create_product(db: Session, data: ProductAdminIn) -> Product:
    fields = data.model_dump()
    fields["name"] = fields["name"].strip()
    fields["image"] = _normalize_image(fields["image"])
    validate_product(fields)
    _ensure_name_free(db, fields["name"])
    product = Product(**fields)
    db.add(product)
    _commit(db)
    db.refresh(product)
    return product


def update_product(db: Session, product_id: int, patch: ProductAdminPatch) -> Product:
    # Same row lock as orders take, so stock is read and written without an order in between.
    product = db.scalars(
        select(Product).where(Product.id == product_id)
        .with_for_update(key_share=True).execution_options(populate_existing=True)
    ).one_or_none()
    if product is None:
        raise not_found("商品不存在")
    changes = {k: v for k, v in patch.model_dump(exclude_unset=True).items() if v is not None}
    stock_was = changes.pop("stock_was", None)
    if "stock" in changes and stock_was is not None and stock_was != product.stock:
        stock = product.stock
        db.rollback()
        raise HTTPException(status_code=409, detail=f"库存已被订单改动（现为 {stock}），请刷新后再改")
    if "name" in changes:
        changes["name"] = changes["name"].strip()
    if "image" in changes:
        changes["image"] = _normalize_image(changes["image"])
    merged = {c: getattr(product, c) for c in ("kind", "price", "cash_price", "max_deduct_cash", "list_price", "storefront", "buyer_shipping_cents")} | changes
    validate_product(merged)
    # Fulfilment and after-sales use the product kind even for completed orders.
    # This product lock also serializes the check with the first order.
    if merged["kind"] != product.kind and db.scalar(
        select(Order.id).where(Order.product_id == product.id).limit(1)
    ) is not None:
        raise HTTPException(status_code=409, detail="该商品已有订单，不能更改实物或公益类型，请新建商品")
    if "name" in changes:
        _ensure_name_free(db, changes["name"], exclude_id=product.id)
    for field, value in changes.items():
        setattr(product, field, value)
    _commit(db)
    db.refresh(product)
    return product
