from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select

from app.deps import CurrentAdmin, CurrentUser, DB, OptionalUser
from app.errors import bad_request, not_found
from app.models import AppSetting, Event, Order, Season, Submission, User, WorkReferral
from app.rules import CHINA_TZ, china_day, normalize_city
from app.services.common import insert_ignore
from app.services.levels import member_levels
from app.services.flower_summary import flower_summary
from app.services.likes import rankable
from app.services.presenters import aware, user_out

router = APIRouter(tags=["member-center"])


class Preferences(BaseModel):
    large_text: bool = False
    narration: bool = False
    checkin_notice: bool = True


@router.get("/me/accessibility")
def preferences(user: CurrentUser):
    return Preferences(**(user.accessibility or {}))


@router.put("/me/accessibility")
def set_preferences(data: Preferences, db: DB, user: CurrentUser):
    user.accessibility = data.model_dump()
    db.commit()
    return data


@router.get("/me/center")
def center(db: DB, user: CurrentUser):
    profile = user_out(db, user)
    today = china_day()
    season_id = db.scalar(select(Season.id).where(Season.publication == "published", Season.ends_on >= today).order_by(Season.starts_on).limit(1))
    if season_id is None:
        season_id = db.scalar(select(Season.id).where(Season.publication.in_(("published","archived"))).order_by(Season.ends_on.desc()).limit(1))
    current = db.scalar(select(func.count()).select_from(Submission).join(Event)
                        .where(Submission.user_id == user.id, Event.season_id == season_id)) if season_id else 0
    pending = db.scalar(select(func.count()).select_from(Order).where(Order.user_id == user.id, Order.status == "shipped"))
    return dict(profile=profile, today=flower_summary(db, user).today, current_works=current,
                previous_works=profile.submission_count - current, awaiting_receipt=pending,
                level=sum(user.growth_value >= threshold for threshold, _ in member_levels(db)),
                days=max(1, (today - aware(user.created_at).astimezone(CHINA_TZ).date()).days + 1),
                accessibility=preferences(user))


@router.get("/center/rankings")
def leaderboard(db: DB, user: OptionalUser, scope: Literal["all", "city"] = "all",
                season_id: int | None = None, offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=50)] = 3):
    order = (Submission.like_count.desc(), Submission.id.asc())
    stmt = rankable(select(Submission.id.label("id"), Submission.user_id, Submission.title,
                           Submission.like_count, Event.title.label("event_title"), User.city,
                           func.row_number().over(order_by=order).label("rank"))
                    .select_from(Submission).join(User, User.id == Submission.user_id)
                    .join(Event, Event.id == Submission.event_id))
    if season_id is not None:
        stmt = stmt.where(Event.season_id == season_id)
    if scope == "city":
        if not user or not user.city:
            raise bad_request("请先设置所在城市")
        stmt = stmt.where(User.city == user.city)
    ranked = stmt.subquery()
    mine = db.scalar(select(func.min(ranked.c.rank)).where(ranked.c.user_id == user.id)) if user else None
    rows = db.execute(select(ranked).order_by(ranked.c.rank).offset(offset).limit(limit + 1)).mappings().all()
    return dict(items=[dict(r, mine=bool(user and r["user_id"] == user.id)) for r in rows[:limit]],
                has_more=len(rows) > limit, my_rank=mine)


@router.get("/admin/users/{user_id}/progress")
def member_progress(user_id: int, db: DB, admin: CurrentAdmin):
    user=db.get(User,user_id)
    if not user or user.deleted_at:
        raise not_found("会员不存在")
    return flower_summary(db,user)


@router.get("/admin/rankings")
def admin_rankings(db: DB, admin: CurrentAdmin, season_id: int | None = None, city: str = "",
                   offset: Annotated[int,Query(ge=0)] = 0):
    visits = select(func.count()).select_from(WorkReferral).where(WorkReferral.work_id == Submission.id).scalar_subquery()
    stmt = rankable(select(Submission.id, Submission.title, Submission.like_count, User.nickname, User.city,
                           Event.title.label("event"), visits.label("visits"))
                    .select_from(Submission).join(User, User.id == Submission.user_id).join(Event))
    if season_id:
        stmt = stmt.where(Event.season_id == season_id)
    if city.strip():
        stmt = stmt.where(User.city == normalize_city(city))
    records = db.execute(stmt.order_by(Submission.like_count.desc(), Submission.id).offset(offset).limit(51)).mappings().all()
    return {"items":[dict(r,rank=offset+i+1) for i,r in enumerate(records[:50])],"more":len(records)>50}


SupportEmail = Annotated[str, Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=160)]


class Support(BaseModel):
    email: SupportEmail = "18321354168@163.com"
    wechat: str = Field(default="", max_length=80)
    contact_qr: str = Field(default="", pattern=r"^(https://[^\s]+|upload:support/[0-9a-f]{64}\.webp)?$", max_length=500)
    group_qr: str = Field(default="", pattern=r"^(https://[^\s]+|upload:support/[0-9a-f]{64}\.webp)?$", max_length=500)
    group_name: str = Field(default="银龄社群", max_length=60)
    group_size: int | None = Field(default=None, ge=0)
    hours: str = Field(default="工作日 9:00—20:00", max_length=60)
    response: str = Field(default="", max_length=60)
    phone: str = Field(default="", pattern=r"^[0-9+() -]{0,25}$")
    online: bool = False


@router.get("/support")
def support(db: DB):
    from app.rules import asset_url
    values = support_config(db).model_dump()
    for key in ("contact_qr", "group_qr"):
        values[key] = asset_url(values[key]) or ""
    return values


@router.get("/admin/support")
def editable_support(db: DB, admin: CurrentAdmin):
    return support_config(db)


def support_config(db):
    setting = db.get(AppSetting, "member_support")
    return Support(**setting.value) if setting else Support()


class SupportUpdate(Support):
    email: SupportEmail | None = None

    @field_validator("email", mode="before")
    @classmethod
    def trim_email(cls, value):
        return (value.strip() or None) if isinstance(value, str) else value


@router.put("/admin/support", response_model=Support)
def save_support(data: SupportUpdate, db: DB, admin: CurrentAdmin):
    key = "member_support"
    db.execute(insert_ignore(db, AppSetting).values(key=key, value=Support().model_dump())
               .on_conflict_do_nothing(index_elements=["key"]))
    setting = db.scalar(select(AppSetting).where(AppSetting.key == key).with_for_update())
    changes = data.model_dump(exclude_unset=True)
    if data.email is None:
        changes.pop("email", None)
    saved = Support.model_validate({**setting.value, **changes})
    setting.value = saved.model_dump()
    db.commit()
    return saved
