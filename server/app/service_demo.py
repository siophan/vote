"""Load the supplied December service-page examples into a local development database."""
from sqlalchemy import select
from app.models import Product, ServiceItem


def seed_service_demo(db):
    food = "category-food.webp"
    family = "category-family.webp"
    kit = db.scalar(select(Product).where(Product.name == "三九滋补汤料包"))
    if not kit:
        kit = Product(name="三九滋补汤料包", category="药膳养生", image=food, kind="goods", price=0,
                      cash_price=2990, max_deduct_cash=598, stock=20, storefront=True, sort_order=30)
        db.add(kit)
        db.flush()
    def add(key, kind, title, position, **content):
        if not db.scalar(select(ServiceItem.id).where(ServiceItem.demo_key == key)):
            db.add(ServiceItem(demo_key=key, kind=kind, title=title, content=content, sort_order=position,
                               product_id=kit.id if kind == "kit" else None))

    add("soup", "kit", "三九滋补汤料包", 1, image=food, badge="料包直供", summary="独立小包 · 免洗直煮 · 附教程")
    add("winter-class", "course", "节气药膳课 · 冬至场", 2, image=food, badge="线上课", summary="药膳师王老师",
        starts_at="2026-12-12T14:00:00+08:00", ends_at="2026-12-12T15:00:00+08:00",
        body="课程内容：冬至家常汤的配料、备菜和炖煮示范。")
    add("pork", "recipe", "张阿姨《拿手红烧肉》", 3, image=food, summary="冬季暖心季 · 冬至家宴 · 获奖菜谱",
        body="食材：五花肉、生姜、生抽、老抽、冰糖。\n五花肉切块焯水，煸出油脂。加入姜片、酱油、冰糖和热水，小火炖至软烂，最后收汁。")
    add("lamb", "recipe", "赵阿姨《萝卜羊肉煲》", 4, image=food, summary="冬季暖心季 · 冬至家宴 · 优秀菜谱",
        body="食材：羊肉、白萝卜、生姜、葱。\n羊肉切块焯水后与姜葱一起炖煮，肉软后加入萝卜，炖至熟透后调味。")
    add("west-lake", "trip", "杭州西湖 · 冬日慢行 2 日", 5, image=family, badge="1月成团",
        summary="苏堤慢步 · 龙井问茶 · 温泉泡汤，节奏放缓，不赶行程", tags=["全程领队陪同", "含旅游保险", "60 岁同游团"],
        price_cents=69900, offer="会员减50", ends_at="2027-02-01T00:00:00+08:00",
        body="第一天：西湖苏堤慢步，傍晚温泉休闲。\n第二天：龙井问茶，午后返程。")
    add("wuyi", "trip", "武义温泉 · 暖冬康养 3 日", 6, image=family, badge="2月成团",
        summary="温泉养生 · 药膳宴 · 古村漫步，适合长辈的暖冬线路", tags=["全程领队陪同", "含旅游保险", "双人均可报名"],
        price_cents=109900, offer="双人同行减200", ends_at="2027-03-01T00:00:00+08:00",
        body="第一天：抵达武义，温泉休闲。\n第二天：古村漫步、品尝药膳宴。\n第三天：自由活动后返程。")
    for position, (key, topic, title, img, viewers) in enumerate([
        ("winter-live", "养生科普", "冬季养生：三九天这样吃更暖身", "category-digital.webp", 12000),
        ("talent-live", "才艺展播", "银发才艺秀直播专场", "category-talent.webp", 8642),
        ("shop-live", "源头好货", "源头好货 · 特惠开抢", "reward-grain-box.webp", 5318)], 7):
        add(key, "live", title, position, image=img, state="live", topic=topic, viewers=viewers,
            summary="龄花里养生课堂 · 药膳师王老师和你聊" if position == 7 else topic,
            ends_at="2026-12-09T00:00:00+08:00")
    add("calligraphy", "live", "书法名家线上课", 10, image="category-culture.webp", topic="才艺展播",
        state="upcoming", starts_at="2026-12-09T19:30:00+08:00")
    db.commit()


if __name__ == "__main__":
    from app.db import SessionLocal
    with SessionLocal() as db:
        if db.get_bind().url.host not in {"localhost", "127.0.0.1", "::1"}:
            raise SystemExit("Development fixtures require a local database")
        # Local fixtures only. Never bring the retired catalogue back into a current database.
        from app.upgrade_v2_data import SERVICE_V3_ITEMS
        for key, kind, title, order, content in SERVICE_V3_ITEMS:
            if not db.scalar(select(ServiceItem.id).where(ServiceItem.demo_key == key)):
                db.add(ServiceItem(demo_key=key, kind=kind, title=title, sort_order=order, content=content))
        db.commit()
