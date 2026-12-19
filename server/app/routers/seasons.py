from fastapi import APIRouter
from sqlalchemy import delete, distinct, func, select

from app.deps import DB, CurrentUser, OptionalUser
from app.errors import bad_request, not_found
from app.models import AppSetting, Product, Enrollment, Event, Season, SeasonReservation, Submission, User, WorkReferral
from app.rules import asset_url, china_day
from app.services.common import insert_ignore
from app.services.ledger import lock_user
from app.services.events import enrolled_event_ids, get_event_or_404
from app.services.presenters import event_out, product_out
from app.services.storefront import config
from app.services.seasons import default_honor, entry_groups, season_covers, season_status, visible_event

router = APIRouter(tags=["seasons"])
PERIOD_NUMERALS = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五"}


def short_date(day):
    return f"{day.month}/{day.day}"


def season_info(season,number):
    return dict(id=season.id, number=number, label=f"第{PERIOD_NUMERALS.get(number, number)}期",
                title=season.title, start=season.starts_on,
                end=season.ends_on, dates=f"{short_date(season.starts_on)}—{short_date(season.ends_on)}",
                deadline=short_date(season.ends_on), status=season_status(season))


@router.get("/seasons")
def calendar(db: DB, user: OptionalUser):
    seasons = db.scalars(select(Season).where(Season.publication.in_(("published","archived"))).order_by(Season.sort_order,Season.id)).all()
    today = china_day()
    upcoming = [s for s in seasons if s.publication == "published" and s.ends_on >= today]
    current = min(upcoming, key=lambda s: s.starts_on) if upcoming else max(seasons,key=lambda s:s.ends_on,default=None)
    events = db.scalars(select(Event).where(visible_event()).order_by(Event.season_id, Event.sort_order, Event.id)).unique().all()
    per_period = {s.id: [] for s in seasons}
    enrollment_ids = enrolled_event_ids(db,user,[e.id for e in events])
    counts = dict(db.execute(select(Event.season_id,func.count(distinct(Enrollment.user_id))).join(Enrollment)
                             .group_by(Event.season_id)).all())
    saved = set(db.scalars(select(SeasonReservation.season_id).where(
        SeasonReservation.user_id == user.id))) if user else set()
    covers = season_covers(db)
    periods = {s.id: dict(**season_info(s,i),cover_url=asset_url(covers.get(s.id)),saved=s.id in saved,participants=counts.get(s.id,0),entries=per_period[s.id]) for i,s in enumerate(seasons,1)}
    flowers = config(db)["flower_enabled"]
    regular_events = []
    for event in events:
        if event.is_regular:
            card = event_out(event, event.id in enrollment_ids, flower_enabled=flowers).model_dump()
            card.update(season_id=None, label="常规赛事", dates="每半月一期 · 长期开放", deadline="半月出榜",
                        registration_open=card["status_text"] != "报名已截止")
            regular_events.append(card)
            continue
        if event.season_id not in periods:
            continue
        period = periods[event.season_id]
        card = event_out(event, event.id in enrollment_ids, flower_enabled=flowers).model_dump()
        card.update(season_id=event.season_id,label=period["label"],dates=period["dates"],deadline=period["deadline"])
        if period["status"] != "进行中":
            card["status_text"] = period["status"]
        card["registration_open"] = period["status"] == "进行中" and card["status_text"] != "报名已截止"
        period["entries"].append(card)
    if not current:
        return {"seasons": [], "current": None, "events": [], "participants": 0, "regular_events": regular_events}
    rows = list(periods.values())
    active = periods[current.id]
    cards = active["entries"]
    participants = active["participants"]
    rewards = {e.reward_product_id:e.reward_product for e in events if e.season_id==current.id and e.reward_product and e.reward_product.active and e.reward_product.storefront and not e.reward_product.cash_price}
    saved_gifts = db.get(AppSetting, f"home_gifts:{current.id}")
    home_gifts = rewards.values()
    if saved_gifts and saved_gifts.value:
        available = {p.id:p for p in db.scalars(select(Product).where(Product.id.in_(saved_gifts.value), Product.active,
                                                  Product.storefront, Product.cash_price == 0, Product.kind == "goods"))}
        home_gifts = [available[i] for i in saved_gifts.value if i in available]
    if not flowers:
        home_gifts, rewards = [], {}
    return {"home_gifts":[product_out(p) for p in home_gifts], "rewards": [product_out(p) for p in rewards.values()], "seasons": rows, "current": active, "events": cards, "regular_events": regular_events, "participants": participants}


@router.get("/season-events/{event_id}")
def event_programme(event_id: int, db: DB):
    event = get_event_or_404(db, event_id)
    season = db.get(Season, event.season_id) if event.season_id else None
    ordered = db.scalars(select(Season.id).where(Season.publication.in_(("published","archived"))).order_by(Season.sort_order,Season.id)).all()
    honor = db.get(AppSetting, f"event-honor:{event.id}")
    background = db.get(AppSetting, f"entry-background:{event.id}")
    from app.models import ZoneEntry
    zone = db.get(ZoneEntry, event.id) if season is None else None
    return {"season": season_info(season,ordered.index(season.id)+1) if season else None, "groups": entry_groups(event),
            "entry_background_url": asset_url(background.value) if background else None,
            "honor": (honor.value if honor else default_honor(event)) or None, "zone": zone.zone if zone else None}


@router.put("/seasons/{season_id}/reservation")
def reserve(season_id: int, db: DB, user: CurrentUser):
    season = db.get(Season, season_id, with_for_update={"read": True})
    if not season or season.publication != "published":
        raise not_found("赛期不存在")
    if china_day() >= season.starts_on:
        raise bad_request("该赛期已开赛，无法预约")
    if lock_user(db, user.id).deleted_at:
        raise bad_request("账号已注销，无法预约")
    db.execute(insert_ignore(db, SeasonReservation).values(season_id=season.id, user_id=user.id)
               .on_conflict_do_nothing(index_elements=["season_id", "user_id"]))
    db.commit()
    return {"saved": True}


@router.delete("/seasons/{season_id}/reservation")
def cancel(season_id: int, db: DB, user: CurrentUser):
    db.execute(delete(SeasonReservation).where(SeasonReservation.season_id == season_id,
                                               SeasonReservation.user_id == user.id))
    db.commit()
    return {"saved": False}


@router.post("/submissions/{work_id}/referral")
def record_referral(work_id: int, sender_id: int, db: DB, user: CurrentUser):
    work = db.get(Submission, work_id)
    from app.services.work_control import is_public
    if not work or not is_public(db, work.id):
        raise not_found("作品不存在")
    sender = db.get(User, sender_id)
    # The author opening their own work is not a share; nor is "sharing" to oneself.
    if sender and not sender.frozen and not sender.deleted_at and user.id not in (sender.id, work.user_id):
        db.execute(insert_ignore(db, WorkReferral).values(work_id=work_id, sender_id=sender.id, viewer_id=user.id)
                   .on_conflict_do_nothing(index_elements=["work_id", "sender_id", "viewer_id"]))
        db.commit()
    return {"ok": True}


@router.get("/zones")
def zones(db: DB, user: OptionalUser):
    """Standing zones (e.g. 大秧歌) and their events, open outside the seasonal programme."""
    from app.models import ZoneEntry
    from app.zones import ZONES, zone_event
    rows = db.execute(select(Event, ZoneEntry.zone).join(ZoneEntry, ZoneEntry.event_id == Event.id)
                      .where(zone_event()).order_by(Event.sort_order, Event.id)).all()
    mine = enrolled_event_ids(db, user, [e.id for e, _ in rows])
    flowers = config(db)["flower_enabled"]
    out = []
    for name, meta in ZONES.items():
        entries = [event_out(e, e.id in mine, flower_enabled=flowers).model_dump() for e, zone in rows if zone == name]
        if entries:
            out.append(dict(name=name, desc=meta["desc"], cover_url=asset_url(meta["cover"]),
                            reward_text=meta["reward_text"], count=len(entries), entries=entries))
    return {"zones": out}
