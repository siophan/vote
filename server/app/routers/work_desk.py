"""Operations views are separate from public submissions and the member's own history."""
from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, or_, select

from app.admin_roles import ROLE_TABS
from app.deps import CurrentAdmin, DB
from app.errors import bad_request, not_found
from app.models import PlaybackError
from app.models import Event, Season, Submission as S, User, WorkControl as C, WorkPrize as P, utcnow, ZoneEntry
from app.routers.common import Pagination
from app.rules import CHINA_TZ, asset_url, normalize_city
from app.schemas import FeedPatch
from app.services.presenters import aware, submission_out
from app.services.seasons import entry_groups
from app.services.images import member_cover_name, work_cover_url
from app.services.submissions import lock_submission, member_cover_file, update_feed_info
from app.services.work_control import decision, is_public, public_filter, record, visible_ids, withdraw_prize

router = APIRouter(tags=["work operations"])
PG = Annotated[Pagination, Depends()]
HIDDEN = C.hidden.is_(True)
BIN = C.recycled.is_(True)
FLAG = or_(S.risk_flag, C.broken.is_(True))
CURRENT = S.event_id.in_(visible_ids())
ONLINE = and_(*public_filter())


class Filters(BaseModel):
    q: str = Field(default="", max_length=120)
    status: Literal["all", "pending", "approved", "rejected", "hidden", "flag", "bin", "playback",
                    "online", "home", "popular", "won", "draft", "published", "unissued", "issued"] = "all"
    scope: Literal["all", "current", "history", "regular"] = "all"
    season: int | None = None
    event: int | None = None
    group: str = ""
    mode: Literal["all", "link", "platform_find"] = "all"
    marker: Literal["all", "test", "other"] = "all"
    city: str = ""
    tag: str = ""
    start: date | None = None
    end: date | None = None
    view: Literal["works", "review", "ranking", "awards", "stats"] = "works"


def base(f):
    stmt = (select(S.id).select_from(S).join(Event, Event.id == S.event_id)
            .join(User, User.id == S.user_id).outerjoin(C, C.work_id == S.id).outerjoin(P, P.work_id == S.id))
    if f.view == "ranking":
        stmt = stmt.where(ONLINE)
    if f.view == "awards":
        stmt = stmt.where(or_(ONLINE, P.work_id.is_not(None)))
    if f.scope == "history":
        stmt = stmt.where(~CURRENT)
    if f.scope == "regular":
        stmt = stmt.where(Event.is_regular)
    if f.scope == "current":
        stmt = stmt.where(CURRENT)
    if f.season:
        stmt = stmt.where(Event.season_id == f.season)
    if f.event:
        stmt = stmt.where(S.event_id == f.event)
    if f.group:
        stmt = stmt.where(S.entry_group == f.group)
    if f.mode != "all":
        stmt = stmt.where(S.submit_mode == f.mode)
    if f.marker != "all":
        test = or_(User.openid.startswith("lhl-preview-"),
                   func.coalesce(S.feed_token, "").like("token/smoke-%"),
                   func.coalesce(S.video_url, "").like("%/smoke%"))
        stmt = stmt.where(test if f.marker == "test" else ~test)
    if f.tag:
        stmt = stmt.where(C.tag == f.tag)
    if f.city.strip():
        stmt = stmt.where(User.city == normalize_city(f.city))
    if f.start and f.end and f.start > f.end:
        raise bad_request("起始日期不能晚于结束日期")
    if f.start:
        stmt = stmt.where(S.created_at >= datetime.combine(f.start, time.min, CHINA_TZ))
    if f.end:
        stmt = stmt.where(S.created_at <= datetime.combine(f.end, time.max, CHINA_TZ))
    term = f.q.strip()
    if term:
        cond = [c.icontains(term, autoescape=True) for c in
                (S.title, S.finder_nickname, S.video_url, User.nickname, Event.title, C.tag, P.name)]
        if term.lstrip("#").isascii() and term.lstrip("#").isdigit() and len(term) <= 10:
            cond.append(S.id == int(term.lstrip("#")))
        stmt = stmt.where(or_(*cond))
    return stmt


def conditions():
    recent = select(PlaybackError.work_id).where(PlaybackError.reported_at >= utcnow() - timedelta(days=1))
    return dict(all=~BIN, pending=and_(~BIN, S.status=="pending"), approved=and_(~BIN, S.status=="approved"),
                playback=and_(~BIN, S.id.in_(recent)),
                rejected=and_(~BIN, S.status=="rejected"), hidden=and_(~BIN, HIDDEN), flag=and_(~BIN, FLAG),
                bin=BIN, online=ONLINE, home=and_(ONLINE,C.homepage), popular=and_(ONLINE,C.popular),
                won=P.work_id.is_not(None), draft=and_(P.work_id.is_not(None),P.published_at.is_(None)),
                published=and_(ONLINE,P.published_at.is_not(None)),
                unissued=and_(P.published_at.is_not(None),P.issued_at.is_(None),P.prize!=""),
                issued=P.issued_at.is_not(None))


def ordered(f):
    stmt = base(f)
    if f.view != "awards" or f.status != "all":
        stmt = stmt.where(conditions()[f.status])
    if f.view in ("ranking", "awards"):
        return stmt.order_by(S.like_count.desc(), S.id)
    return stmt.order_by(S.id if f.status == "pending" else S.id.desc())


def prize_info(p):
    if not p:
        return None
    return dict(name=p.name, certificate=p.certificate, prize=p.prize,
                number=f"LHL-{p.work_id:08d}", issued_at=aware(p.issued_at) if p.issued_at else None,
                published_at=aware(p.published_at) if p.published_at else None)


def rows(db, ids, details=False):
    if not ids:
        return []
    stmt = (select(S, C, P, Season.title, CURRENT.label("current"), ONLINE.label("online"), ZoneEntry.zone)
            .select_from(S).join(Event, Event.id == S.event_id).outerjoin(Season, Season.id == Event.season_id)
            .outerjoin(ZoneEntry, ZoneEntry.event_id == Event.id)
            .outerjoin(C, C.work_id == S.id).outerjoin(P, P.work_id == S.id).where(S.id.in_(ids)))
    indexed = {}
    for w, c, p, period, current, online, zone in db.execute(stmt).unique():
        data = dict(id=w.id, event_title=w.event.title, event_id=w.event_id,
                    season="常规赛事" if w.event.is_regular else period or (f"{zone}专区" if zone else "未关联赛期"),
                    title=w.title, nickname=w.author.nickname, author_id=w.user_id, city=w.author.city,
                    created_at=aware(w.created_at), reviewed_at=aware(w.reviewed_at) if w.reviewed_at else None,
                    entry_group=w.entry_group or w.event.geo, submit_mode=w.submit_mode,
                    finder_nickname=w.finder_nickname, status=w.status, risk=w.risk_flag,
                    current=current, online=online, frozen=w.author.frozen or bool(w.author.deleted_at),
                    likes=w.like_count, visits=w.share_count, upload_rewarded=w.upload_rewarded,
                    interaction=w.interaction_flowers, cover=work_cover_url(w),
                    member_cover=bool(member_cover_name(w.cover_url)),
                    fallback=asset_url(w.event.cover), has_link=bool(w.video_url), has_token=bool(w.feed_token),
                    is_demo=w.author.is_demo, test=w.author.is_demo or (w.feed_token or "").startswith("token/smoke-") or "/smoke" in (w.video_url or ""),
                    hidden=bool(c and c.hidden), recycled=bool(c and c.recycled), broken=bool(c and c.broken),
                    homepage=bool(c and c.homepage), popular=bool(c and c.popular), tag=c.tag if c else "",
                    revision=c.revision if c else 0, award=prize_info(p))
        if details:
            data.update(history=c.history if c else [], cover_ref=w.cover_url, video_url=w.video_url,
                        feed_token=w.feed_token, groups=entry_groups(w.event), description=w.description,
                        reject_reason=w.reject_reason, receipt=p.receipt if p else "")
        indexed[w.id] = data
    return [indexed[key] for key in ids if key in indexed]


@router.get("/admin/work-desk/options")
def options(db: DB, actor: CurrentAdmin):
    seasons = db.execute(select(Season.id, Season.title).order_by(Season.sort_order, Season.id))
    events = db.execute(select(Event, Event.id.in_(visible_ids())).where(or_(
        Event.id.in_(visible_ids()), Event.id.in_(select(S.event_id)))).order_by(Event.sort_order,Event.id))
    return dict(seasons=[dict(id=k,title=t) for k,t in seasons],
                events=[dict(id=e.id,title=e.title,season=e.season_id,regular=e.is_regular,
                             groups=entry_groups(e),current=active) for e,active in events],
                groups=list(db.scalars(select(S.entry_group).where(S.entry_group.is_not(None)).distinct())),
                tags=list(db.scalars(select(C.tag).where(C.tag!="").distinct().order_by(C.tag))))


FiltersIn = Annotated[Filters, Depends()]


@router.get("/admin/work-desk")
def listing(db: DB, actor: CurrentAdmin, f: FiltersIn, pg: PG):
    expr = conditions()
    if f.view == "awards":
        expr["all"] = S.id.is_not(None)
    counts = db.execute(base(f).with_only_columns(*[
        func.count(case((condition, 1))).label(label) for label,condition in expr.items()
    ])).mappings().one()
    ids = db.scalars(ordered(f).offset(pg.offset).limit(pg.page_size)).all()
    return dict(items=rows(db, ids), total=counts[f.status], counts=dict(counts))


@router.get("/admin/work-desk/export")
def export(db: DB, actor: CurrentAdmin, f: FiltersIn):
    from app.services.work_export import spreadsheet
    ids = db.scalars(ordered(f)).all()
    def records():
        for i in range(0,len(ids),250):
            yield from rows(db, ids[i:i+250])
    return Response(spreadsheet(records(), f.view), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="works.xlsx"', "Cache-Control": "no-store"})


@router.get("/admin/work-desk/{key}/cover")
def preview_cover(key: int, db: DB, actor: CurrentAdmin):
    return member_cover_file(db.get(S, key))


@router.get("/admin/work-desk/{key}")
def detail(key: int, db: DB, actor: CurrentAdmin):
    result = rows(db, [key], True)
    if not result:
        raise not_found("作品不存在")
    if "awards" not in ROLE_TABS.get(actor.role, []):
        result[0].pop("receipt", None)
    reports = select(PlaybackError).where(PlaybackError.work_id == key).order_by(PlaybackError.reported_at.desc())
    result[0]["playback_errors"] = [
        dict(at=aware(r.reported_at), environment=r.environment, platform=r.platform, code=r.code,
             app_version=r.app_version, wechat_version=r.wechat_version) for r in db.scalars(reports)
    ]
    return result[0]


@router.patch("/admin/works/{key}")
def edit(key: int, data: FeedPatch, db: DB, actor: CurrentAdmin):
    if data.revision is None:
        raise bad_request("请刷新后操作")
    return submission_out(update_feed_info(db,key,data,actor))


class Item(BaseModel):
    id: int = Field(gt=0)
    revision: int = Field(ge=0)


class Batch(BaseModel):
    items: list[Item] = Field(min_length=1, max_length=100)
    action: Literal["hide","show","recycle","restore","home","unhome","popular","unpopular","broken","fixed","tag"]
    note: str = Field(default="", max_length=200)


@router.post("/admin/works/batch")
def operate(data: Batch, db: DB, actor: CurrentAdmin):
    action = data.action
    labels = dict(hide="下架", show="上架", recycle="移入回收站", restore="恢复", home="首页推荐",
                  unhome="取消首页推荐", popular="热门推荐", unpopular="取消热门推荐",
                  broken="标记播放异常", fixed="解除异常", tag="设置分类")
    if len({i.id for i in data.items}) != len(data.items):
        raise bad_request("请勿重复选择")
    for item in sorted(data.items,key=lambda i:i.id):
        sub = lock_submission(db,item.id)
        c = decision(db,sub,item.revision)
        note = data.note.strip()
        if bool(c.recycled) != (action == "restore"):
            raise bad_request("回收站中的作品请先恢复")
        if action in ("show","home","popular") and (sub.status!="approved" or not db.scalar(
                select(Event.id).where(Event.id==sub.event_id,Event.id.in_(visible_ids())))
                or sub.author.frozen or sub.author.deleted_at):
            raise bad_request(f"作品 #{sub.id} 不符合展示条件，请检查审核、账号和赛事状态")
        if action in ("home","popular") and c.hidden:
            raise bad_request("请先上架作品")
        if action in ("hide","recycle"):
            if action == "hide" and sub.status != "approved":
                raise bad_request("只有已通过的作品可以下架")
            c.hidden = True
            c.recycled = action=="recycle"
            c.homepage = c.popular = False
            note += withdraw_prize(db,sub.id)
        elif action == "restore":
            c.recycled = False
            c.hidden = sub.status == "approved"
        elif action == "show":
            c.hidden = False
        elif action == "tag":
            if len(note)>40:
                raise bad_request("分类最多 40 字")
            c.tag = note
        elif action in ("home","unhome"):
            c.homepage = action=="home"
        elif action in ("popular","unpopular"):
            c.popular = action=="popular"
        else:
            c.broken = action=="broken"
        record(c,actor,labels[action],note)
    db.commit()
    return {"count": len(data.items)}


class PrizeInput(BaseModel):
    revision: int = Field(ge=0)
    action: Literal["save","publish","withdraw","issue","remove"]
    name: str = Field(default="",max_length=60)
    prize: str = Field(default="",max_length=120)
    certificate: str = Field(default="",max_length=120)
    receipt: str = Field(default="",max_length=200)


@router.post("/admin/awards/{key}")
def prize_update(key: int, data: PrizeInput, db: DB, actor: CurrentAdmin):
    sub = lock_submission(db,key)
    c = decision(db,sub,data.revision)
    p = db.get(P,key)
    action = data.action
    if action != "save" and not p:
        raise bad_request("请先保存奖项")
    if action in ("save","publish","issue") and not is_public(db,key):
        raise bad_request("仅可对当前公开作品进行该操作")
    if action == "save":
        if not data.name.strip():
            raise bad_request("请填写奖项名称")
        if p and (p.published_at or p.issued_at):
            raise bad_request("公示中或已发放的记录不可编辑")
        if not p:
            p = P(work_id=key)
            db.add(p)
        p.name, p.prize, p.certificate = data.name.strip(), data.prize.strip(), data.certificate.strip()
        label = "保存奖项"
    elif action == "publish":
        if p.published_at or sub.risk_flag or c.broken:
            raise bad_request("请先完成风控与播放异常复核，且不能重复发布")
        p.published_at = utcnow()
        label = "发布获奖公示"
    elif action == "withdraw":
        p.published_at = None
        label = "撤下获奖公示"
    elif action == "remove":
        if p.published_at or p.issued_at:
            raise bad_request("仅可删除未发布且未发放的草稿")
        db.delete(p)
        label = "删除奖项草稿"
    else:
        if not p.published_at or p.issued_at or not p.prize or not data.receipt.strip():
            raise bad_request("请核对公示、奖品和实际发放凭证，禁止重复登记")
        p.issued_at = utcnow()
        p.receipt = data.receipt.strip()
        label = "登记奖品已发放"
    record(c,actor,label,p.name)
    db.commit()
    return {"ok":True}


@router.get("/events/{event_id}/winners")
def winners(event_id: int, db: DB):
    stmt = (select(P,S.title,User.nickname).select_from(P).join(S,S.id==P.work_id)
            .join(User,User.id==S.user_id).where(S.event_id==event_id,P.published_at.is_not(None),ONLINE)
            .order_by(P.published_at,P.work_id))
    return [dict(**prize_info(p),id=p.work_id,title=title,nickname=nickname) for p,title,nickname in db.execute(stmt)]


@router.get("/admin/event-stats")
def stats(db: DB, actor: CurrentAdmin, f: FiltersIn):
    ids = base(f).where(~BIN).subquery()
    source = (select(S.event_id, Event.title, Season.title.label("period"), Event.is_regular,
                     func.count().label("total"), func.count(func.distinct(S.user_id)).label("authors"),
                     func.count(case((S.status=="pending",1))).label("pending"),
                     func.count(case((S.status=="approved",1))).label("approved"),
                     func.count(case((S.status=="rejected",1))).label("rejected"),
                     func.count(case((ONLINE,1))).label("online"),
                     func.sum(S.like_count).label("likes"), func.sum(S.share_count).label("visits"),
                     func.count(P.work_id).label("awards"), func.count(P.issued_at).label("issued"))
              .select_from(S).join(Event,Event.id==S.event_id).outerjoin(Season,Season.id==Event.season_id)
              .outerjoin(P,P.work_id==S.id).where(S.id.in_(select(ids.c.id)))
              .group_by(S.event_id,Event.title,Season.title,Event.is_regular).order_by(func.count().desc(),S.event_id))
    return [dict(row) for row in db.execute(source).mappings()]
