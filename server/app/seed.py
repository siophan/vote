"""Seed the initial competition programme and the initial product assortment."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import FlowerRuleVersion, Product
from app.season_programme import seed_seasons
from app.zones import seed_zones
from app.services.flower_rules import DEFAULT_RULES
from app.seed_data import DEFAULT_STOCK, PRODUCTS


def seed(db: Session) -> dict[str, int]:
    inserted = seed_seasons(db) + seed_zones(db)
    created = {"events": inserted, "products": 0}
    existing_products = set(db.scalars(select(Product.name)))
    for order, p in enumerate(PRODUCTS):
        if p["name"] in existing_products:
            continue
        db.add(Product(stock=DEFAULT_STOCK, sort_order=order, **p))
        created["products"] += 1

    if db.scalar(select(FlowerRuleVersion.id).limit(1)) is None:
        db.add(FlowerRuleVersion(rules=DEFAULT_RULES.model_dump(), note="初始默认规则", created_by=None))

    db.commit()
    return created


def main() -> None:
    from app.db import SessionLocal

    from app.storefront import seed_storefront

    with SessionLocal() as db:
        created = seed(db)
        seed_storefront(db)
        if created["products"] or created["events"]:
            from app.programme_rewards import initial_home_gifts, link_initial_rewards
            link_initial_rewards(db)
            initial_home_gifts(db)
            db.commit()
    print("seed done, created:", created)


if __name__ == "__main__":
    main()
