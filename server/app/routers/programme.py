from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError

from app.deps import DB, CurrentAdmin, get_current_admin
from app.admin_roles import permitted
from app.config import UPLOADS_DIR
from app.rules import asset_url
from app.errors import bad_request, not_found
from app.models import Event, Product, Season, SeasonReservation, User, SeasonEntry, AppSetting
from app.services.presenters import aware
from app.services.seasons import configured_event, season_covers, validate_deadlines, default_honor

router = APIRouter(prefix="/admin/programme", dependencies=[Depends(get_current_admin)])
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class Period(BaseModel):
    title: Name
    cover: str | None = Field(default=None, max_length=500)
    sort_order: int = Field(default=0,ge=0)
    starts_on: date
    ends_on: date
    publication: Literal["draft", "published", "archived"] = "draft"


class Contest(BaseModel):
    topic_tag: str = Field(default="", max_length=80)
    interactive_tag: str = Field(default="", max_length=80)
    share_template: str = Field(default="", max_length=300)
    entry_groups: list[Name] | None = Field(default=None, max_length=30)
    honor: str = Field(default="", max_length=60)
    entry_background: str = Field(default="", max_length=500, pattern=r"^(?:upload:events/[0-9a-f]{64}\.webp|https://[^\s]+|[\w.-]+\.(?:png|jpe?g|webp))?$")
    subtitle: str = Field(default="", max_length=100)
    category: str = Field(default="", max_length=60)
    badge_image: str = Field(default="", max_length=500)
    ai_label: str = Field(default="", max_length=40)
    heat: int = Field(default=0, ge=0, le=2147483647)
    title: str = Field(min_length=1,max_length=100,pattern=r".*\S.*")
    sort_order: int = Field(default=0,ge=0)
    desc: str = Field(default="", max_length=4000)
    cover: str = Field(default="", max_length=500)
    reward_product_id: int | None = None
    registration_ends_at: AwareDatetime | None = None
    voting_ends_at: AwareDatetime | None = None


def persist(db, obj, fields, *, season_cover=None):
    for key, value in fields.items():
        setattr(obj, key, value)
    db.add(obj)
    try:
        if season_cover is not None:
            db.flush()
            db.merge(AppSetting(key=f"season-cover:{obj.id}", value=season_cover))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise bad_request("名称已存在或关联记录发生变化，请刷新后重试") from None
    return {"id": obj.id}


def row(db, model, key):
    obj = db.scalar(select(model).where(model.id==key).with_for_update(of=model))
    if obj is None or (model is Season and obj.publication == "retired"):
        raise not_found("记录不存在")
    return obj


def save_period(db, obj, data):
    if data.ends_on < data.starts_on:
        raise bad_request("结束日期不能早于开始日期")
    if obj.publication == "archived" and data.publication == "draft":
        raise bad_request("历史赛期不能改为草稿")
    if obj.publication == "published" and data.publication == "draft":
        raise bad_request("已发布的赛期请归档")
    if obj.id and (obj.starts_on != data.starts_on or obj.ends_on != data.ends_on):
        # Event editors also hold this season lock. Removed entries no longer
        # inherit dates and must not prevent edits to the remaining contests.
        deadlines = select(Event.registration_ends_at, Event.voting_ends_at).join(SeasonEntry).where(
            Event.season_id == obj.id)
        for registration, voting in db.execute(deadlines):
            validate_deadlines(registration, voting, data)
    return persist(db, obj, data.model_dump(exclude={'cover'}), season_cover=data.cover)


@router.get("")
def programme(db: DB):
    hidden = {int(k.split(":")[1]) for k in db.scalars(select(AppSetting.key).where(AppSetting.key.startswith("regular-hidden:")))}
    honors = {r.key:r.value for r in db.scalars(select(AppSetting).where(AppSetting.key.startswith("event-honor:")))}
    gifts = {r.key:r.value for r in db.scalars(select(AppSetting).where(AppSetting.key.like("home_gifts:%")))}
    backgrounds = {r.key: r.value for r in db.scalars(select(AppSetting).where(AppSetting.key.startswith("entry-background:")))}
    covers = season_covers(db)
    return dict(seasons=[dict(id=s.id, cover=covers.get(s.id, ''), home_gifts=gifts.get(f"home_gifts:{s.id}", []), **{k: getattr(s, k) for k in Period.model_fields if k != 'cover'}) for s in
                         db.scalars(select(Season).where(Season.publication!="retired").order_by(Season.sort_order,Season.id))],
                products=[dict(id=p.id, name=p.name, price=p.price, image_url=asset_url(p.image)) for p in db.scalars(select(Product).where(
                    Product.active, Product.storefront, Product.cash_price == 0, Product.kind == "goods").order_by(Product.sort_order))],
                events=[dict(id=e.id, season_id=e.season_id, participant_count=e.participant_count, like_count=e.like_count,
                             entry_background=backgrounds.get(f"entry-background:{e.id}", ""),
                             regular=e.is_regular or e.id in hidden, published=e.is_regular,
                             honor=honors.get(f"event-honor:{e.id}", default_honor(e)),
                             **{k:getattr(e,k) for k in Contest.model_fields if k not in {"entry_background","honor"}})
                        for e in db.scalars(select(Event).where(configured_event(published=False) | Event.id.in_(hidden)).order_by(Event.sort_order,Event.id)).unique()])


@router.post("/seasons")
def create_period(data: Period, db: DB):
    return save_period(db, Season(), data)


@router.delete("/seasons/{key}")
def remove_period(key: int, db: DB):
    season = row(db,Season,key)
    season.publication = "retired"
    db.commit()
    return {"id":key}


@router.put("/seasons/{key}")
def change_period(key: int, data: Period, db: DB):
    return save_period(db, row(db, Season, key), data)


class HomeGifts(BaseModel):
    product_ids: list[int] = Field(max_length=4)
    product_images: dict[int, Annotated[str, StringConstraints(pattern=r"^upload:products/[0-9a-f]{64}\.webp$")]] = Field(default_factory=dict, max_length=4)


@router.put("/seasons/{key}/gifts")
def choose_home_gifts(key: int, data: HomeGifts, db: DB, admin: CurrentAdmin):
    from app.services.common import insert_ignore
    row(db, Season, key)
    ids=data.product_ids
    available=db.scalars(select(Product).where(Product.id.in_(ids),Product.active,Product.storefront,
                            Product.cash_price == 0, Product.kind == "goods").order_by(Product.id).with_for_update()).all()
    if len(available) != len(ids):
        raise bad_request("请选择不同的已上架兑换规格")
    if data.product_images:
        if not permitted(admin.role, "products", {}):
            raise HTTPException(status_code=403, detail="修改商品主图需要商品管理权限")
        if data.product_images.keys() - set(ids):
            raise bad_request("只能更换已选好礼的商品主图")
        for product in available:
            image = data.product_images.get(product.id)
            if image:
                if not (UPLOADS_DIR / image.removeprefix("upload:")).is_file():
                    raise bad_request("请重新上传商品主图")
                product.image = image
    setting=f"home_gifts:{key}"
    db.execute(insert_ignore(db,AppSetting).values(key=setting,value=ids)
               .on_conflict_do_update(index_elements=["key"],set_={"value":ids}))
    db.commit()
    return data


@router.get("/seasons/{key}/reservations")
def reservations(key: int, db: DB):
    row(db, Season, key)
    return [dict(r) for r in db.execute(select(User.id, User.nickname, User.city).join(SeasonReservation)
            .where(SeasonReservation.season_id == key, User.deleted_at.is_(None)).order_by(User.id)).mappings()]


def save_event(db, obj, data):
    regular = obj.is_regular or (obj.id and obj.season_id is None and db.get(AppSetting, f"regular-hidden:{obj.id}"))
    period = None if regular else row(db, Season, obj.season_id)
    fields = data.model_dump(exclude_unset=True)
    honor = fields.pop("honor", None)
    background = fields.pop("entry_background", None)
    if background and background.startswith("upload:") and not (UPLOADS_DIR / background.removeprefix("upload:")).is_file():
        raise bad_request("报名投稿背景图不存在，请重新上传")
    data.title=data.title.strip()
    duplicates=select(Event.id).where(Event.title==data.title)
    duplicates = duplicates.where(Event.is_regular.is_(True)) if regular else duplicates.join(SeasonEntry).where(Event.season_id==obj.season_id)
    if obj.id:
        duplicates=duplicates.where(Event.id!=obj.id)
        if not regular and not db.get(SeasonEntry,obj.id):
            raise not_found("主题赛已移除")
    if db.scalar(duplicates):
        raise bad_request("已有同名常规赛事" if regular else "本期已有同名主题赛")
    if data.reward_product_id:
        p = row(db, Product, data.reward_product_id)
        if not p.active or not p.storefront or p.cash_price or p.kind != "goods":
            raise bad_request("请选择已上架的商城实物兑换规格")
    if {"registration_ends_at", "voting_ends_at"} & fields.keys():
        registration = fields.get("registration_ends_at", obj.registration_ends_at)
        voting = fields.get("voting_ends_at", obj.voting_ends_at)
        # An existing manual voting stop also caps implicit registration.
        # Editing the title alone must not require reopening the competition.
        unchanged_stop = (registration is None and obj.registration_ends_at is None and
                          voting and obj.voting_ends_at and aware(voting) == aware(obj.voting_ends_at))
        validate_deadlines(voting if unchanged_stop else registration, voting, period)
        # SQLite drops offsets. Persist the same UTC instant on both backends.
        for key in ("registration_ends_at", "voting_ends_at"):
            if fields.get(key) is not None:
                fields[key] = aware(fields[key])
    if obj.reward_product_id and "reward_product_id" in data.model_fields_set and data.reward_product_id is None:
        obj.reward_text = ""
    if {"subtitle", "category"} & data.model_fields_set:
        parts = (fields.get(k, getattr(obj, k)) for k in ("subtitle", "category"))
        obj.track = " · ".join(filter(None, parts))[:100] or (obj.track if regular else "")
    if obj.id is None:
        obj.title = data.title
        db.add(obj)
        db.flush()
        if not regular:
            db.add(SeasonEntry(event_id=obj.id))
    if honor is not None:
        db.merge(AppSetting(key=f"event-honor:{obj.id}", value=honor))
    if background is not None:
        db.merge(AppSetting(key=f"entry-background:{obj.id}", value=background))
    fields["title"] = data.title
    return persist(db, obj, fields)


@router.post("/regular")
def add_regular(data: Contest, db: DB):
    return save_event(db, Event(is_regular=True, geo="全国", status_text="报名进行中", video_status="视频号投稿"), data)


@router.put("/regular/{key}/publication")
def publish_regular(key: int, published: bool, db: DB):
    event = row(db, Event, key)
    marker = db.get(AppSetting, f"regular-hidden:{key}")
    if event.season_id is not None or not (event.is_regular or marker):
        raise not_found("常规赛事不存在")
    if published and marker:
        if db.scalar(select(Event.id).where(Event.is_regular.is_(True), Event.title == event.title)):
            raise bad_request("已有同名常规赛事，请先修改名称")
        db.delete(marker)
    if not published and not marker:
        db.add(AppSetting(key=f"regular-hidden:{key}", value=True))
    return persist(db, event, {"is_regular": published})


@router.post("/seasons/{key}/events")
def add_contest(key: int,data: Contest,db: DB):
    return save_event(db,Event(season_id=key,geo="全国",status_text="报名进行中",video_status="视频号投稿"),data)


@router.delete("/events/{key}")
def remove_contest(key:int, db:DB):
    event=row(db,Event,key)
    row(db,Season,event.season_id)
    entry=db.get(SeasonEntry,key)
    if entry:
        db.delete(entry)
    db.commit()
    return {"id":key}


@router.put("/events/{key}")
def change_contest(key: int, data: Contest, db: DB):
    return save_event(db, row(db, Event, key), data)
