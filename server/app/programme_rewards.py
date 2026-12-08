"""Resolve the original season catalogue once, without rewriting existing SKU prices or stock."""
from sqlalchemy import select
from app.models import AppSetting, Event, Product, Season

INITIAL_SKUS = {
    "全家福相框礼盒": ("全家福相框礼盒", 460, "category-family.webp"),
    "舞台麦克风支架": ("舞台麦克风支架", 420, "category-talent.webp"),
    "暖心保温杯": ("暖心保温杯 500ml", 440, "category-family.webp"),
    "书法字帖套装": ("书法字帖套装 全套", 350, "category-culture.webp"),
    "轻食食养礼盒": ("轻食食养礼盒", 520, "reward-food-box.webp"),
    "艾草暖腰带": ("艾草暖腰带", 520, "reward-warm-belt.webp"),
}


def initial_home_gifts(db):
    title = db.scalar(select(Season.title).where(Season.id == 1))
    if title != "冬季暖心季" or db.get(AppSetting,"home_gifts:1"):
        return
    ids = []
    for name, cents, desc in [
        ("艾草暖腰带",68000,"健身打卡、太极和健步走赛事季奖励"),
        ("轻食食养礼盒",52000,"家常菜、面点和节气食养赛事奖励"),
        ("舞台麦克风支架",42000,"才艺秀赛事人气奖励，唱出高光时刻"),
        ("书法字帖套装 全套",36000,"手作与书法赛事奖励，含笔墨纸砚"),
    ]:
        p = db.scalar(select(Product).where(Product.name == name, Product.storefront, Product.cash_price == 0))
        if not p:
            p=db.scalar(select(Product).where(Product.name==name,Product.cash_price==0,Product.kind=="goods"))
            if not p and name=="舞台麦克风支架":
                p=Product(name=name,category="好物兑换",price=420,stock=0,image="category-talent.webp")
                db.add(p)
                db.flush()
            if p:
                p.storefront=True
        if p:
            ids.append(p.id)
            if not p.list_price:
                p.list_price = cents
            if not p.reward_desc:
                p.reward_desc = desc
    if ids:
        db.add(AppSetting(key="home_gifts:1", value=ids))
    db.flush()


def link_initial_rewards(db):
    for event in db.scalars(select(Event).where(Event.season_id.is_not(None), Event.reward_product_id.is_(None))).unique():
        data = INITIAL_SKUS.get(event.reward_text.split(" · ")[0])
        if not data:
            continue
        name, flowers, image = data
        product = db.scalar(select(Product).where(Product.name == name))
        if product is None:
            product = Product(name=name, price=flowers, stock=0, image=image, category="好物兑换", storefront=True)
            db.add(product)
            db.flush()
        if product.kind == "goods" and not product.cash_price:
            product.storefront = True
            event.reward_product_id = product.id
    db.flush()
