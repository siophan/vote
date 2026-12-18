"""The four slots are independent of Season and Event, including identical titles."""
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select

from app.errors import bad_request, not_found
from app.models import AppSetting, User, YanggeAward, YanggeReservation, YanggeVote, YanggeWork
from app.rules import asset_url, china_day
from app.services.common import insert_ignore

SETTING = "campaign:yangge"
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Copy = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Media = Annotated[str, StringConstraints(max_length=500, pattern=r"^(?:upload:(?:events|submissions)/[0-9a-f]{64}\.webp|https://[^\s]+)?$")]


class Event(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    key: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,39}$")
    title: Name
    category: Name
    label: Name
    description: Copy
    summary: Copy
    brief: Copy
    enabled: bool
    image: Media = ""
    cover: Media = ""


class Period(BaseModel):
    id: int = Field(ge=1, le=4)
    name: Name
    start: date
    end: date
    theme: Copy
    events: list[Event] = Field(min_length=1, max_length=30)


class Settings(BaseModel):
    revision: int = Field(ge=0)
    published: bool
    hide_legacy_banner: bool = False
    title: Name
    subtitle: Name
    venue: Name
    rules: Copy
    periods: list[Period] = Field(min_length=4, max_length=4)

    def period(self, number):
        if number not in (1, 2, 3, 4):
            raise not_found("专题赛期不存在")
        return self.periods[number - 1]

    def event(self, number, key):
        for item in self.period(number).events:
            if item.key == key:
                return item
        raise not_found("该期没有此专题赛事")

    def check(self):
        expected = self.periods[0].start
        for i, p in enumerate(self.periods, 1):
            if p.id != i or p.start != expected or (p.end - p.start).days != 14 or p.end.year > 2100:
                raise bad_request("四期须按顺序连续排列，每期 15 天")
            expected = p.end + timedelta(days=1)
            if len({e.key for e in p.events}) != len(p.events):
                raise bad_request("同一期内赛事标识不能重复")


DEFAULT = Settings.model_validate_json((Path(__file__).parents[1] / "yangge_defaults.json").read_text(encoding="utf8"))
DEFAULT.check()


def setting_row(db, *, edit=False):
    db.execute(insert_ignore(db, AppSetting).values(key=SETTING, value=DEFAULT.model_dump(mode="json"))
               .on_conflict_do_nothing(index_elements=["key"]))
    return db.scalar(select(AppSetting).where(AppSetting.key == SETTING).with_for_update(read=not edit))


def settings(db, *, public=True, writing=False):
    row = setting_row(db) if writing else db.get(AppSetting, SETTING)
    config = Settings.model_validate(row.value) if row else DEFAULT
    if public and not config.published:
        raise not_found("专题暂未开放")
    return config


def update(db, data):
    data.check()
    row = setting_row(db, edit=True)
    old = Settings.model_validate(row.value)
    if old.revision != data.revision:
        raise bad_request("配置已更新，请刷新后再编辑")
    used = set(db.execute(select(YanggeWork.period, YanggeWork.event_key)
                          .join(User).where(User.deleted_at.is_(None)).distinct()).all())
    reserved = set(db.scalars(select(YanggeReservation.period).join(User).where(User.deleted_at.is_(None))))
    for p in data.periods:
        prev = old.period(p.id)
        if p.start != prev.start and (p.id in reserved or any(n == p.id for n, _ in used)):
            raise bad_request("已有投稿或预约，不能移动对应赛期")
        keys = {e.key for e in p.events}
        if any(n == p.id and key not in keys for n, key in used):
            raise bad_request("已有投稿的赛事只能下架，不能移除")
    data.revision += 1
    row.value = data.model_dump(mode="json")
    db.commit()
    return data


def public_schedule(db, user):
    cfg = settings(db)
    today = china_day()
    saved = set(db.scalars(select(YanggeReservation.period).where(
        YanggeReservation.user_id == user.id))) if user else set()
    current = next((p.id for p in cfg.periods if p.end >= today), 4)
    data = cfg.model_dump(mode="json")
    for p, out in zip(cfg.periods, data["periods"]):
        state = ("ended" if p.end < today else "live" if p.start <= today
                 else "soon" if p.id <= current + 1 else "wait")
        out.update(state=state, saved=p.id in saved, future=p.start > today,
                   status={"ended": "已结束", "live": "报名中", "soon": "即将开启", "wait": "未开始"}[state],
                   remaining=max(0, (p.end - today).days),
                   progress=max(0, min(100, round(((today - p.start).days + 1) * 100 / 15))))
        out["events"] = [dict(e, image=asset_url(e["image"]), cover=asset_url(e["cover"]))
                         for e in out["events"] if e["enabled"]]
    return dict(data, current=current)


def listing(db, cfg, *, period=None, event_key=None, status=None, mine=None, viewer=None,
            admin=False, board=False, offset=0, limit=30):
    votes = (select(YanggeVote.work_id, func.count().label("score"))
             .join(User, User.id == YanggeVote.user_id)
             .where(User.deleted_at.is_(None), User.frozen.is_(False))
             .group_by(YanggeVote.work_id).subquery())
    score = func.coalesce(votes.c.score, 0)
    stmt = (select(YanggeWork, User, score).join(User, User.id == YanggeWork.user_id)
            .outerjoin(votes, votes.c.work_id == YanggeWork.id))
    stmt = stmt.where(User.deleted_at.is_(None))
    if period:
        stmt = stmt.where(YanggeWork.period == period)
    if event_key:
        stmt = stmt.where(YanggeWork.event_key == event_key)
    if status:
        stmt = stmt.where(YanggeWork.status == status)
    if mine:
        stmt = stmt.where(YanggeWork.user_id == mine.id)
    if board or (not mine and not admin):
        from sqlalchemy import tuple_
        active = [(p.id, e.key) for p in cfg.periods for e in p.events if e.enabled]
        stmt = stmt.where(YanggeWork.status == "approved",
                          User.frozen.is_(False), tuple_(YanggeWork.period, YanggeWork.event_key).in_(active))
    if mine or (admin and status != "approved"):
        stmt = stmt.order_by(YanggeWork.id.desc())
    else:
        stmt = stmt.order_by(score.desc(), YanggeWork.id)
    rows = db.execute(stmt.offset(offset).limit(limit + 1)).all()
    ids = [w.id for w, _, _ in rows[:limit]]
    liked = set(db.scalars(select(YanggeVote.work_id).where(
        YanggeVote.user_id == viewer.id, YanggeVote.work_id.in_(ids)))) if viewer and ids else set()
    awards = {}
    for award in db.scalars(select(YanggeAward).where(YanggeAward.work_id.in_(ids))):
        awards.setdefault(award.work_id, []).append(dict(kind=award.kind, title=award.title, flowers=award.flowers))
    items = []
    for w, author, count in rows[:limit]:
        event = cfg.event(w.period, w.event_key)
        item = dict(id=w.id, period=w.period, event=w.event_key, eventTitle=event.title, name=author.nickname,
                    avatar=asset_url(author.avatar_url), score=count, liked=w.id in liked,
                    title=w.title or event.title, image=asset_url(w.cover or event.image),
                    awards=awards.get(w.id, []), status=w.status, created_at=w.created_at,
                    video_url=w.video_url, feed_token=w.feed_token)
        if admin or mine:
            item.update(reason=w.reason)
        if admin:
            item.update(user_id=w.user_id, cover=w.cover, reviewer_id=w.reviewer_id, enabled=event.enabled)
        items.append(item)
    return dict(items=items, more=len(rows) > limit)
