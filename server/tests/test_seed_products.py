from app.seed_data import PRODUCTS
from app.services.products import validate_product


def test_seed_products_follow_admin_price_rules():
    for p in PRODUCTS:
        fields = {"cash_price": 0, "max_deduct_cash": 0} | p
        validate_product(fields)  # raises on a rule violation


def test_seed_product_names_are_unique():
    names = [p["name"] for p in PRODUCTS]
    assert len(names) == len(set(names))
