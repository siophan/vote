"""Initial assortment from the 龄花优选 V1.0 shopping page."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Product
from app.services.common import claim_initial_seed
from app.services.pricing import STOREFRONT_DEDUCT_PERCENT

REWARDS = (
    ("精选杂粮礼盒 2kg", 1200, "reward-grain-box.webp"),
    ("药膳养生茶包 30袋", 1800, "category-food.webp"),
    ("暖心保温杯 500ml", 2200, "category-family.webp"),
    ("书法字帖套装 全套", 3600, "category-culture.webp"),
)

OFFERS = (
    ("东北五常大米 5kg 新米", "精选好物", 5900, 8900, "reward-grain-box.webp"),
    ("节气药膳滋补礼盒", "药膳养生", 7900, 12800, "category-food.webp"),
    ("轻便防滑老人健步鞋", "适老用品", 9900, 15900, "category-family.webp"),
    ("家庭日用清洁礼包 12件", "日用百货", 3900, 5900, "reward-grain-box.webp"),
    ("轻食食养礼盒 节气款", "节气礼盒", 8900, 13900, "category-food.webp"),
    ("加绒护膝保暖套装", "适老用品", 4900, 7900, "category-family.webp"),
)


def seed_storefront(db: Session, *, initial_stock: int = 0) -> None:
    rows = [dict(name=name, price=price, category="好物兑换", image=image)
            for name, price, image in REWARDS]
    rows.extend(dict(name=name, price=0, category=category, cash_price=cash, list_price=original,
                     max_deduct_cash=cash * STOREFRONT_DEDUCT_PERCENT // 100, image=image)
                for name, category, cash, original, image in OFFERS)
    names = [row["name"] for row in rows]
    already = db.scalar(select(Product.id).where(Product.name.in_(names)).limit(1)) is not None
    if claim_initial_seed(db, "seed:storefront", already_seeded=already):
        for position, row in enumerate(rows):
            db.add(Product(**row, kind="goods", storefront=True, featured=True,
                           sort_order=position, stock=initial_stock))
    db.commit()
