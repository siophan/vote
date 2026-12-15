"""The safe part of upgrade_v2_data, for production (run once, idempotent):
- content:brand with the three photo banners, only when no brand content is saved yet;
- invite codes for users that have none;
- the vendor's themed events that a season does not have yet, added at the end of the season
  with zero heat/participants/likes; events already in a season are left as they are, and ones
  removed from the season in the admin stay removed.

With --services, also the vendor's 12 service items (academy / diet / retreat) that are not
there yet, as ordinary items (no demo_key, so no "设计稿演示内容" note) using the service-*.jpg
photos; existing items are left as they are.

With --regular, also the vendor's 2 standing regular events (大秧歌扭起来, 健身养生打卡) that are
not there yet, with zero heat/participants/likes; ones already there (published or hidden in the
admin) are left as they are.

Products, prices, home gifts, regular events, cash-product costs and the demo OPC channel are
not touched (see upgrade_v2_data for those).

    python -m app.rollout_v2_basics [--services] [--regular]            # apply
    python -m app.rollout_v2_basics [--services] [--regular] --dry-run  # report, then roll back
"""

from __future__ import annotations

import copy
import sys

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import AppSetting, Event, Product, Season, SeasonEntry, ServiceItem, User, ZoneEntry
from app.routers.content import DEFAULTS as CONTENT_DEFAULTS
from app.services.opc import ensure_user_invite_code
from app.upgrade_v2_data import REGULAR_EVENTS, SEASON_THEMES, SERVICE_V3_ITEMS


BANNERS = [("banner-bg-community.jpg", "媒体共建"), ("banner-bg-sponsor.jpg", "总冠名"), ("banner-bg-shop.jpg", "平价商城")]


def brand_content() -> dict:
    content = copy.deepcopy(CONTENT_DEFAULTS["brand"])
    for banner, (image, name) in zip(content["banners"], BANNERS):
        banner["image"], banner["name"] = image, name
    return content


def reward(db: Session, text: str) -> tuple[Product | None, str]:
    """Link the prize the way the admin allows (a flower-only storefront good) and quote its live price."""
    name = text.split(" · ")[0].strip()
    product = db.scalar(
        select(Product)
        .where(Product.name.startswith(name), Product.active.is_(True), Product.storefront.is_(True),
               Product.cash_price == 0, Product.kind == "goods")
        .order_by(Product.id)
    )
    return (product, f"{name} · {product.price} 朵") if product else (None, text)


def run(db: Session) -> dict:
    summary = {"brand": "kept", "invite_codes": 0, "events_added": [], "events_kept": 0}

    if db.get(AppSetting, "content:brand") is None:
        db.add(AppSetting(key="content:brand", value={"revision": 1, "content": brand_content()}))
        summary["brand"] = "added"

    for user in db.scalars(select(User).where(User.invite_code.is_(None)).order_by(User.id)).all():
        ensure_user_invite_code(db, user)
        summary["invite_codes"] += 1

    for season_id, themes in SEASON_THEMES.items():
        if db.get(Season, season_id) is None:
            continue
        in_season = select(Event).join(SeasonEntry, SeasonEntry.event_id == Event.id).where(Event.season_id == season_id)
        # All of the season's events, not only listed ones: the admin's 移除主题赛 drops the entry but keeps
        # the event row, and such a removed contest must not come back as a new event.
        titles = set(db.scalars(select(Event.title).where(Event.season_id == season_id)))
        if season_id == 1 and "冬日全家福" in titles:
            titles.add("冬日全家福专场")
        order = db.scalar(in_season.with_only_columns(func.max(Event.sort_order)))
        order = -1 if order is None else order
        for cfg in themes:
            if cfg["title"] in titles:
                summary["events_kept"] += 1
                continue
            order += 1
            product, text = reward(db, cfg["reward_text"])
            subtitle, category = (part.strip() for part in cfg["track"].split("·", 1))
            event = Event(
                season_id=season_id, title=cfg["title"], track=cfg["track"], subtitle=subtitle, category=category,
                cover=cfg["cover"], badge_image=cfg.get("badge_image", ""), desc=cfg["desc"], ai_label=cfg["ai_label"],
                reward_text=text, reward_product_id=product.id if product else None,
                topic_tag=cfg["topic_tag"], interactive_tag=cfg["interactive_tag"], share_template=cfg["share_template"],
                geo="全国", status_text="报名进行中", video_status="视频号投稿",
                sort_order=order, featured=False, is_regular=False, heat=0, participant_count=0, like_count=0,
            )
            db.add(event)
            db.flush()
            db.add(SeasonEntry(event_id=event.id))
            summary["events_added"].append((season_id, event.id, event.title, text))
    db.flush()
    return summary


def add_services(db: Session) -> list[tuple[int, str, str]]:
    added = []
    for key, kind, title, order, content in SERVICE_V3_ITEMS:
        if db.scalar(select(ServiceItem.id).where(ServiceItem.kind == kind, ServiceItem.title == title)):
            continue
        item = ServiceItem(kind=kind, title=title, sort_order=order, active=True,
                           content={**copy.deepcopy(content), "image": "service-" + key.split("-")[-1] + ".jpg"})
        db.add(item)
        db.flush()
        added.append((item.id, kind, title))
    return added


def add_regular_events(db: Session) -> list[tuple[int, str]]:
    added = []
    for position, cfg in enumerate(REGULAR_EVENTS):
        same = select(Event.id).outerjoin(ZoneEntry, ZoneEntry.event_id == Event.id).where(
            Event.season_id.is_(None), Event.title == cfg["title"], ZoneEntry.event_id.is_(None))
        if db.scalar(same):
            continue
        event = Event(
            season_id=None, is_regular=True, title=cfg["title"], track=cfg["track"], cover=cfg["cover"],
            desc=cfg["desc"], ai_label=cfg["ai_label"], reward_text=cfg["reward_text"], topic_tag=cfg["topic_tag"],
            interactive_tag=cfg["interactive_tag"], share_template=cfg["share_template"],
            geo="全国", status_text="报名进行中", video_status="视频号投稿",
            sort_order=position, heat=0, participant_count=0, like_count=0,
        )
        db.add(event)
        db.flush()
        added.append((event.id, event.title))
    return added


def main() -> None:
    dry = "--dry-run" in sys.argv
    with SessionLocal() as db:
        summary = run(db)
        if "--services" in sys.argv:
            summary["services_added"] = add_services(db)
        if "--regular" in sys.argv:
            summary["regular_added"] = add_regular_events(db)
        db.rollback() if dry else db.commit()
    for row in summary.pop("events_added"):
        print("  + season %s event %s %s (%s)" % row)
    print(("DRY RUN, rolled back: " if dry else "ROLLOUT_V2_BASICS_OK: ") + str(summary))


if __name__ == "__main__":
    main()
