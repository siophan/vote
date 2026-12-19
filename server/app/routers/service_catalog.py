from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import func, select, update

from app.deps import CurrentAdmin, CurrentUser, DB, OptionalUser
from app.services.work_control import is_public, public_filter
from app.errors import bad_request, not_found
from app.models import Product, ServiceBooking, ServiceItem, Submission, User
from app.rules import asset_url
from app.services.common import insert_ignore
from app.services.ledger import lock_user

router = APIRouter(tags=["services"])
Kind = Literal["kit", "course", "recipe", "trip", "live", "academy", "diet", "retreat"]
BOOKING_CLOSES_AT_START = {"course", "trip", "retreat"}
GROUP_KINDS = ("trip", "retreat")
# Bookings that count as a service record for OPC attribution. Free live reminders and academy sign-ups do not.
ATTRIBUTING_KINDS = {"course", "trip", "retreat"}


class Content(BaseModel):
    image: str = Field(default="", max_length=500)
    summary: str = Field(default="", max_length=250)
    body: str = Field(default="", max_length=6000)
    badge: str = Field(default="", max_length=40)
    tags: list[str] = Field(default_factory=list, max_length=10)
    price_cents: int = Field(default=0, ge=0)
    offer: str = Field(default="", max_length=60)
    topic: str = Field(default="", max_length=40)
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    state: Literal["open", "live", "upcoming", "ended"] = "open"
    home_order: int | None = Field(default=None, ge=1, le=1000)
    capacity: int | None = Field(default=None, ge=1, le=100000)
    viewers: int = Field(default=0, ge=0)
    room_appid: str = Field(default="", pattern=r"^(wx[0-9a-fA-F]{16})?$")
    room_path: str = Field(default="", max_length=512)
    # Service V3 fields (杏林学堂 / 药膳食养 / 康养游学)
    instructor: str = Field(default="", max_length=80)
    instructor_badge: str = Field(default="", max_length=8)
    duration: str = Field(default="", max_length=20)
    video_url: str = Field(default="", max_length=1000)
    location: str = Field(default="", max_length=80)
    featured: bool = False
    category_label: str = Field(default="", max_length=40)


class ItemInput(BaseModel):
    kind: Kind
    title: str = Field(min_length=1, max_length=100)
    content: Content
    product_id: int | None = None
    submission_id: int | None = None
    active: bool = True
    sort_order: int = 0


class BookingInput(BaseModel):
    party_size: int = Field(default=1, ge=1, le=20)


def display_image(item):
    # Match the bundled mini-program thumbnails until an editor replaces one.
    image = item.content.get("image", "")
    if item.demo_key and item.demo_key.startswith("v3-"):
        from app.upgrade_v2_data import SERVICE_V3_ITEMS
        for key, kind, _, _, original in SERVICE_V3_ITEMS:
            if key == item.demo_key and item.kind == kind and original.get("image") == image:
                return "service-" + key.split("-")[-1] + ".jpg"
    return image


def booked_places(db, item_id):
    return db.scalar(select(func.sum(ServiceBooking.party_size)).join(User)
                     .where(ServiceBooking.item_id == item_id, User.deleted_at.is_(None))) or 0


def public_item(db, item, booking=None):
    c = Content.model_validate(item.content)
    data = c.model_dump(mode="json")
    now = datetime.now(UTC)
    if c.ends_at and c.ends_at <= now:
        data["state"] = "ended"
    elif c.starts_at and c.starts_at <= now and (c.state == "upcoming" or item.kind in BOOKING_CLOSES_AT_START):
        data["state"] = "ended"  # A scheduled time alone cannot confirm a broadcast; a group that left takes no one.
    if item.kind in GROUP_KINDS and c.capacity:
        taken = booked_places(db, item.id)
        data["remaining"] = max(0, c.capacity - taken)
    if item.kind == "kit":
        p = db.get(Product, item.product_id) if item.product_id else None
        from app.services.storefront import config
        if not p or not p.active or p.cash_price <= 0 or not config(db)["cash_enabled"]:
            return None
        data.update(price_cents=p.cash_price, stock=p.stock)
    if item.submission_id:
        work = db.get(Submission, item.submission_id)
        if not eligible_recipe(db, work):
            return None
        data["author"] = work.author.nickname
        data["work_title"] = work.title
    return dict(**data, id=item.id, kind=item.kind, title=item.title, image_url=asset_url(display_image(item)),
                product_id=item.product_id, submission_id=item.submission_id, demo=bool(item.demo_key),
                party_size=booking.party_size if booking else 0)


def eligible_recipe(db, work):
    return work and is_public(db, work.id)


@router.get("/services")
def catalogue(db: DB, user: OptionalUser, kind: Kind | None = None):
    stmt = select(ServiceItem).where(ServiceItem.active.is_(True))
    if kind:
        stmt = stmt.where(ServiceItem.kind == kind)
    saved = {b.item_id: b for b in db.scalars(select(ServiceBooking).where(
        ServiceBooking.user_id == user.id, ServiceBooking.party_size > 0))} if user else {}
    return [row for item in db.scalars(stmt.order_by(ServiceItem.sort_order, ServiceItem.id))
            if (row := public_item(db, item, saved.get(item.id))) is not None]


@router.get("/services/v3")
def catalogue_v3(db: DB, user: OptionalUser):
    """服务页 V3：杏林学堂 / 药膳食养 / 康养游学 三模块结构（不含直播）."""
    rows = db.scalars(
        select(ServiceItem)
        .where(ServiceItem.active.is_(True), ServiceItem.kind.in_(("academy", "diet", "retreat")))
        .order_by(ServiceItem.sort_order, ServiceItem.id)
    ).all()
    saved = {b.item_id: b for b in db.scalars(select(ServiceBooking).where(
        ServiceBooking.user_id == user.id, ServiceBooking.party_size > 0))} if user else {}
    grouped = {"academy": [], "diet": [], "retreat": []}
    for item in rows:
        row = public_item(db, item, saved.get(item.id))
        if row is not None and item.kind in grouped:
            grouped[item.kind].append(row)
    return grouped


@router.get("/services/{item_id}")
def detail(item_id: int, db: DB, user: OptionalUser):
    item = db.get(ServiceItem, item_id)
    booking = db.get(ServiceBooking, (item_id, user.id)) if user else None
    row = public_item(db, item, booking) if item and item.active else None
    if not row:
        raise not_found("该服务已下架")
    return row


@router.put("/services/{item_id}/booking")
def book(item_id: int, data: BookingInput, db: DB, user: CurrentUser):
    item = db.scalar(select(ServiceItem).where(ServiceItem.id == item_id).with_for_update())
    if not item or not item.active:
        raise not_found("该服务已下架")
    if item.kind not in {"course", "trip", "live", "academy", "retreat"}:
        raise bad_request("该服务不接受报名")
    if lock_user(db, user.id).deleted_at:
        raise bad_request("账号已注销，无法预约")
    row = public_item(db, item)
    required = "upcoming" if item.kind == "live" else "open"
    if row["state"] != required or (item.kind not in {"trip", "retreat"} and data.party_size != 1):
        raise bad_request("请核对报名人数和开放时间")
    # The item row is locked above, so this read cannot race another booking of the same item.
    existing = db.get(ServiceBooking, (item.id, user.id))
    if item.kind in GROUP_KINDS and row.get("capacity"):
        if data.party_size > row["remaining"] + (existing.party_size if existing else 0):
            raise bad_request("该团期剩余名额不足")
    values = {"party_size": data.party_size}
    if existing and not existing.party_size:
        values["created_at"] = datetime.now(UTC)  # rebooking after a cancellation joins the roster afresh
    db.execute(insert_ignore(db, ServiceBooking).values(item_id=item.id, user_id=user.id, party_size=data.party_size)
               .on_conflict_do_update(index_elements=["item_id", "user_id"], set_=values))
    # Attribution is extended once per user and item: changing the party size, or cancelling and booking again
    # (the cancelled row is kept with party_size 0), must not renew it for another 12 months.
    if existing is None and item.kind in ATTRIBUTING_KINDS:
        from app.services.opc import touch_attribution
        touch_attribution(db, user.id)
    db.commit()
    return {"party_size": data.party_size}


@router.delete("/services/{item_id}/booking")
def cancel(item_id: int, db: DB, user: CurrentUser):
    # Keep a zero-size row so a later rebooking is recognised and does not extend attribution again.
    db.execute(update(ServiceBooking).where(ServiceBooking.item_id == item_id, ServiceBooking.user_id == user.id)
               .values(party_size=0))
    db.commit()
    return {"party_size": 0}


@router.get("/admin/service-options")
def service_options(db: DB, admin: CurrentAdmin):
    products = select(Product.id, Product.name).where(Product.cash_price > 0, Product.active).order_by(Product.name)
    works = (select(Submission.id, Submission.title, User.nickname).select_from(Submission)
             .join(User, User.id == Submission.user_id)
             .where(*public_filter())
             .order_by(Submission.id.desc()))
    return {"products":[dict(r) for r in db.execute(products).mappings()],
            "works":[dict(r) for r in db.execute(works).mappings()]}


@router.get("/admin/services")
def admin_items(db: DB, admin: CurrentAdmin, kind: Kind | None = None):
    totals = (select(ServiceBooking.item_id, func.sum(ServiceBooking.party_size).label("people"))
              .join(User).where(User.deleted_at.is_(None), ServiceBooking.party_size > 0)
              .group_by(ServiceBooking.item_id).subquery())
    stmt = select(ServiceItem, totals.c.people).outerjoin(totals, totals.c.item_id == ServiceItem.id)
    if kind:
        stmt = stmt.where(ServiceItem.kind == kind)
    return [dict(id=i.id, kind=i.kind, title=i.title, content=i.content, active=i.active, sort_order=i.sort_order,
                 product_id=i.product_id, submission_id=i.submission_id, demo=bool(i.demo_key),
                 preview_image=display_image(i), booked=people or 0)
            for i, people in db.execute(stmt.order_by(ServiceItem.sort_order, ServiceItem.id))]


@router.get("/admin/services/retreat-bookings")
def retreat_bookings(db: DB, admin: CurrentAdmin):
    stmt = (select(ServiceBooking, User.nickname, User.city)
            .join(ServiceItem, ServiceItem.id == ServiceBooking.item_id)
            .join(User, User.id == ServiceBooking.user_id)
            .where(ServiceItem.kind.in_(GROUP_KINDS), ServiceBooking.party_size > 0, User.deleted_at.is_(None))
            .order_by(ServiceBooking.created_at.desc(), ServiceBooking.item_id, ServiceBooking.user_id))
    return [dict(item_id=b.item_id, user_id=b.user_id, nickname=nickname, city=city,
                 party_size=b.party_size, created_at=b.created_at) for b, nickname, city in db.execute(stmt)]


@router.delete("/admin/services/{item_id}/bookings/{user_id}")
def cancel_retreat_booking(item_id: int, user_id: int, db: DB, admin: CurrentAdmin):
    item = db.scalar(select(ServiceItem).where(ServiceItem.id == item_id, ServiceItem.kind.in_(GROUP_KINDS))
                     .with_for_update())
    if not item:
        raise not_found("团期不存在")
    result = db.execute(update(ServiceBooking).where(ServiceBooking.item_id == item_id,
                                                    ServiceBooking.user_id == user_id, ServiceBooking.party_size > 0)
                        .values(party_size=0))
    if not result.rowcount:
        raise not_found("该报名已取消，请刷新名单")
    db.commit()
    return {"ok": True}


class Publication(BaseModel):
    active: bool


@router.patch("/admin/services/{item_id}/publication")
def publish(item_id: int, data: Publication, db: DB, admin: CurrentAdmin):
    item = db.scalar(select(ServiceItem).where(ServiceItem.id == item_id,
                     ServiceItem.kind.in_(("academy", "diet", "retreat"))).with_for_update())
    if not item:
        raise not_found("未找到该内容")
    item.active = data.active
    db.commit()
    return {"active": item.active}


def save(db, item, data):
    c = data.content
    data.title = data.title.strip()
    if not data.title:
        raise bad_request("请填写名称")
    if data.kind in {"academy", "diet"} and c.video_url:
        try:
            url = urlsplit(c.video_url)
            valid = url.scheme == "https" and url.hostname and not any(ch.isspace() for ch in c.video_url)
        except ValueError:
            valid = False
        if not valid:
            raise bad_request("请填写有效的 HTTPS 视频直链")
    if data.kind in GROUP_KINDS and item.id and c.capacity:
        taken = booked_places(db, item.id)
        if c.capacity < taken:
            raise bad_request("团期人数上限不能小于已报名人数")
    if data.kind == "kit":
        p = db.get(Product, data.product_id) if data.product_id else None
        if not p or p.cash_price <= 0:
            raise bad_request("料包必须关联现金商品")
    elif data.product_id:
        raise bad_request("仅料包可关联商品")
    if data.submission_id and (data.kind != "recipe" or not eligible_recipe(db, db.get(Submission, data.submission_id))):
        raise bad_request("菜谱须关联已审核的参赛作品")
    if c.starts_at and c.ends_at and c.ends_at <= c.starts_at:
        raise bad_request("结束时间须晚于开始时间")
    if data.kind == "live":
        if c.state == "open" or (c.state == "upcoming" and not c.starts_at):
            raise bad_request("请选择直播状态，预告需填写开播时间")
        if c.state == "live" and data.active and not c.room_appid:
            raise bad_request("发布直播前请配置直播间小程序 AppID")
    elif c.state not in {"open", "ended"}:
        raise bad_request("请选择开放或结束状态")
    for key, value in data.model_dump(mode="json").items():
        setattr(item, key, value)
    db.add(item)
    db.commit()
    return {"id": item.id}


@router.post("/admin/services")
def create(data: ItemInput, db: DB, admin: CurrentAdmin):
    return save(db, ServiceItem(), data)


@router.put("/admin/services/{item_id}")
def edit(item_id: int, data: ItemInput, db: DB, admin: CurrentAdmin):
    item = db.scalar(select(ServiceItem).where(ServiceItem.id == item_id).with_for_update())
    if not item:
        raise not_found("服务不存在")
    if item.kind != data.kind:
        raise bad_request("已有服务的类型不可更改")
    # Older editors only submit common fields. Keep V3 metadata unless explicitly cleared.
    if item.kind in {"academy", "diet", "retreat"}:
        fields = {"instructor", "instructor_badge", "duration", "video_url", "location",
                  "category_label", "featured", "tags", "capacity", "price_cents", "offer"}
        missing = fields - data.content.model_fields_set
        original = Content.model_validate(item.content)
        data.content = data.content.model_copy(update={key: getattr(original, key) for key in missing})
    return save(db, item, data)


@router.get("/admin/services/{item_id}/bookings")
def registrations(item_id: int, db: DB, admin: CurrentAdmin):
    rows = db.execute(select(ServiceBooking, User.nickname).join(User, User.id == ServiceBooking.user_id)
                      .where(ServiceBooking.item_id == item_id, ServiceBooking.party_size > 0,
                             User.deleted_at.is_(None)).order_by(ServiceBooking.created_at))
    return [dict(user_id=b.user_id, nickname=name, party_size=b.party_size, created_at=b.created_at) for b, name in rows]
