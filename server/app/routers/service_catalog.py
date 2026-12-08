from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import delete, select, func

from app.deps import CurrentAdmin, CurrentUser, DB, OptionalUser
from app.errors import bad_request, not_found
from app.models import Product, ServiceBooking, ServiceItem, Submission, User
from app.rules import asset_url
from app.services.common import insert_ignore

router = APIRouter(tags=["services"])
Kind = Literal["kit", "course", "recipe", "trip", "live"]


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


def public_item(db, item, booking=None):
    c = Content.model_validate(item.content)
    data = c.model_dump(mode="json")
    now = datetime.now(UTC)
    if c.ends_at and c.ends_at <= now:
        data["state"] = "ended"
    elif c.starts_at and c.starts_at <= now and (c.state == "upcoming" or item.kind == "course"):
        data["state"] = "ended"  # A scheduled time alone cannot confirm a broadcast.
    if item.kind == "trip" and c.capacity:
        taken = db.scalar(select(func.sum(ServiceBooking.party_size)).where(ServiceBooking.item_id == item.id)) or 0
        data["remaining"] = max(0, c.capacity - taken)
    if item.kind == "kit":
        p = db.get(Product, item.product_id) if item.product_id else None
        if not p or not p.active or p.cash_price <= 0:
            return None
        data.update(price_cents=p.cash_price, stock=p.stock)
    if item.submission_id:
        work = db.get(Submission, item.submission_id)
        if not eligible_recipe(work):
            return None
        data["author"] = work.author.nickname
        data["work_title"] = work.title
    return dict(**data, id=item.id, kind=item.kind, title=item.title, image_url=asset_url(c.image),
                product_id=item.product_id, submission_id=item.submission_id, demo=bool(item.demo_key),
                party_size=booking.party_size if booking else 0)


def eligible_recipe(work):
    return (work and work.status == "approved"
            and not work.author.frozen and not work.author.deleted_at)


@router.get("/services")
def catalogue(db: DB, user: OptionalUser, kind: Kind | None = None):
    stmt = select(ServiceItem).where(ServiceItem.active.is_(True))
    if kind:
        stmt = stmt.where(ServiceItem.kind == kind)
    saved = {b.item_id: b for b in db.scalars(select(ServiceBooking).where(
        ServiceBooking.user_id == user.id))} if user else {}
    return [row for item in db.scalars(stmt.order_by(ServiceItem.sort_order, ServiceItem.id))
            if (row := public_item(db, item, saved.get(item.id))) is not None]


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
    if item.kind not in {"course", "trip", "live"}:
        raise bad_request("该服务不接受报名")
    row = public_item(db, item)
    required = "upcoming" if item.kind == "live" else "open"
    if row["state"] != required or (item.kind != "trip" and data.party_size != 1):
        raise bad_request("请核对报名人数和开放时间")
    if item.kind == "trip" and row.get("capacity"):
        existing = db.get(ServiceBooking,(item.id,user.id))
        if data.party_size > row["remaining"] + (existing.party_size if existing else 0):
            raise bad_request("该团期剩余名额不足")
    db.execute(insert_ignore(db, ServiceBooking).values(item_id=item.id, user_id=user.id, party_size=data.party_size)
               .on_conflict_do_update(index_elements=["item_id", "user_id"], set_={"party_size": data.party_size}))
    db.commit()
    return {"party_size": data.party_size}


@router.delete("/services/{item_id}/booking")
def cancel(item_id: int, db: DB, user: CurrentUser):
    db.execute(delete(ServiceBooking).where(ServiceBooking.item_id == item_id, ServiceBooking.user_id == user.id))
    db.commit()
    return {"party_size": 0}


@router.get("/admin/service-options")
def service_options(db: DB, admin: CurrentAdmin):
    products = select(Product.id, Product.name).where(Product.cash_price > 0, Product.active).order_by(Product.name)
    works = (select(Submission.id, Submission.title, User.nickname).select_from(Submission)
             .join(User, User.id == Submission.user_id)
             .where(Submission.status == "approved", ~User.frozen, User.deleted_at.is_(None))
             .order_by(Submission.id.desc()))
    return {"products":[dict(r) for r in db.execute(products).mappings()],
            "works":[dict(r) for r in db.execute(works).mappings()]}


@router.get("/admin/services")
def admin_items(db: DB, admin: CurrentAdmin):
    return [dict(id=i.id, kind=i.kind, title=i.title, content=i.content, active=i.active, sort_order=i.sort_order,
                 product_id=i.product_id, submission_id=i.submission_id, demo=bool(i.demo_key))
            for i in db.scalars(select(ServiceItem).order_by(ServiceItem.sort_order, ServiceItem.id))]


def save(db, item, data):
    c = data.content
    if data.kind == "trip" and item.id and c.capacity:
        taken=db.scalar(select(func.sum(ServiceBooking.party_size)).where(ServiceBooking.item_id==item.id)) or 0
        if c.capacity < taken:
            raise bad_request("团期人数上限不能小于已报名人数")
    if data.kind == "kit":
        p = db.get(Product, data.product_id) if data.product_id else None
        if not p or p.cash_price <= 0:
            raise bad_request("料包必须关联现金商品")
    elif data.product_id:
        raise bad_request("仅料包可关联商品")
    if data.submission_id and (data.kind != "recipe" or not eligible_recipe(db.get(Submission, data.submission_id))):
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
    return save(db, item, data)


@router.get("/admin/services/{item_id}/bookings")
def registrations(item_id: int, db: DB, admin: CurrentAdmin):
    rows = db.execute(select(ServiceBooking, User.nickname).join(User, User.id == ServiceBooking.user_id)
                      .where(ServiceBooking.item_id == item_id).order_by(ServiceBooking.created_at))
    return [dict(user_id=b.user_id, nickname=name, party_size=b.party_size, created_at=b.created_at) for b, name in rows]
