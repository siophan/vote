from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from app.deps import CurrentAdmin, CurrentUser, DB, OptionalUser
from app.errors import bad_request, not_found
from app.models import User, YanggeAward, YanggeReservation, YanggeVote, YanggeWork
from app.rules import china_day, normalize_video_url
from app.services import yangge as campaign
from app.services.common import insert_ignore
from app.services.ledger import apply_delta, lock_user
from app.services.submissions import normalize_feed_token

router = APIRouter(tags=["秧歌迎新年"])


class Entry(BaseModel):
    period: int
    event: str
    video_url: str = Field(max_length=2048)


class Review(BaseModel):
    status: Literal["approved", "rejected"]
    title: str = Field(default="", max_length=100)
    feed_token: str = Field(default="", max_length=494)
    cover: campaign.Media = ""
    reason: str = Field(default="", max_length=300)


class Prize(BaseModel):
    kind: Literal["stage", "final"]
    title: campaign.Name
    flowers: int = Field(ge=0, le=100000, strict=True)


def available(user):
    if user.frozen or user.deleted_at:
        raise bad_request("账号暂不可参与")


def check_open(cfg, period, key):
    p = cfg.period(period)
    if not cfg.event(period, key).enabled:
        raise bad_request("赛事已下架")
    if not p.start <= china_day() <= p.end:
        raise bad_request("当前不在本期活动时间内")


def work(db, work_id):
    row = db.scalar(select(YanggeWork).where(YanggeWork.id == work_id).with_for_update())
    if not row:
        raise not_found("专题作品不存在")
    return row


def commit_unique(db, message):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise bad_request(message) from None


@router.get("/yangge")
def schedule(db: DB, user: OptionalUser):
    return campaign.public_schedule(db, user)


@router.put("/yangge/reservations/{period}")
def reserve(period: int, db: DB, user: CurrentUser):
    cfg = campaign.settings(db, writing=True)
    available(lock_user(db, user.id))
    p = cfg.period(period)
    if china_day() >= p.start or not any(e.enabled for e in p.events):
        raise bad_request("该期暂不可预约")
    db.execute(insert_ignore(db, YanggeReservation).values(period=period, user_id=user.id)
               .on_conflict_do_nothing(index_elements=["period", "user_id"]))
    db.commit()
    return {"saved": True}


@router.delete("/yangge/reservations/{period}")
def cancel(period: int, db: DB, user: CurrentUser):
    db.execute(delete(YanggeReservation).where(YanggeReservation.period == period,
                                                YanggeReservation.user_id == user.id))
    db.commit()
    return {"saved": False}


@router.post("/yangge/works")
def submit(body: Entry, db: DB, user: CurrentUser):
    cfg = campaign.settings(db, writing=True)
    check_open(cfg, body.period, body.event)
    available(lock_user(db, user.id))
    link = normalize_video_url(body.video_url)
    if not link or len(link) > 1000:
        raise bad_request("请粘贴有效的视频号作品链接")
    entry = YanggeWork(period=body.period, event_key=body.event, user_id=user.id, video_url=link)
    db.add(entry)
    commit_unique(db, "该视频已经参加过本专题，不能重复报名")
    return {"id": entry.id, "status": entry.status}


@router.get("/yangge/works")
def works(db: DB, user: OptionalUser, period: int | None = Query(None, ge=1, le=4),
          event: str | None = None, offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100)):
    return campaign.listing(db, campaign.settings(db), period=period, event_key=event, viewer=user,
                            offset=offset, limit=limit)


@router.get("/yangge/mine")
def mine(db: DB, user: CurrentUser, offset: int = Query(0, ge=0)):
    return campaign.listing(db, campaign.settings(db, public=False), mine=user, offset=offset)


@router.post("/yangge/works/{work_id}/vote")
def vote(work_id: int, db: DB, user: CurrentUser):
    cfg = campaign.settings(db, writing=True)
    w = work(db, work_id)
    check_open(cfg, w.period, w.event_key)
    if w.status != "approved" or user.id == w.user_id:
        raise bad_request("只能给其他人已通过审核的作品点赞")
    available(lock_user(db, user.id))
    available(db.get(User, w.user_id))
    result = db.scalar(insert_ignore(db, YanggeVote).values(work_id=w.id, user_id=user.id)
                       .on_conflict_do_nothing(index_elements=["work_id", "user_id"])
                       .returning(YanggeVote.work_id))
    added = result is not None
    db.commit()
    return {"added": added}


@router.get("/admin/yangge")
def dashboard(db: DB, admin: CurrentAdmin):
    cfg = campaign.settings(db, public=False)
    counts = dict(db.execute(select(YanggeWork.status, func.count()).join(User).where(
        User.deleted_at.is_(None)).group_by(YanggeWork.status)).all())
    reservations = dict(db.execute(select(YanggeReservation.period, func.count()).join(User)
                                   .where(User.deleted_at.is_(None)).group_by(YanggeReservation.period)).all())
    return dict(config=cfg, counts=counts, reservations=reservations, today=china_day(), role=admin.role)


@router.put("/admin/yangge/settings")
def save(body: campaign.Settings, db: DB, admin: CurrentAdmin):
    return campaign.update(db, body)


@router.get("/admin/yangge/reservations")
def reservations(db: DB, admin: CurrentAdmin, period: int = Query(ge=1, le=4), offset: int = Query(0, ge=0)):
    rows = db.execute(select(YanggeReservation, User.nickname).join(User)
                      .where(YanggeReservation.period == period, User.deleted_at.is_(None))
                      .order_by(YanggeReservation.created_at.desc(), YanggeReservation.user_id)
                      .limit(31).offset(offset)).all()
    return dict(items=[dict(user_id=r.user_id, name=name, created_at=r.created_at) for r, name in rows[:30]],
                more=len(rows) > 30)


@router.get("/admin/yangge/works")
def queue(db: DB, admin: CurrentAdmin, board: bool = False, period: int | None = Query(None, ge=1, le=4),
          status: Literal["pending", "approved", "rejected"] | None = None,
          event: str | None = None, offset: int = Query(0, ge=0)):
    return campaign.listing(db, campaign.settings(db, public=False), admin=True,
                            status="approved" if board else status, board=board, period=period, event_key=event, offset=offset)


@router.post("/admin/yangge/works/{work_id}/review")
def review(work_id: int, body: Review, db: DB, admin: CurrentAdmin):
    w = work(db, work_id)
    if w.status == "rejected" or db.scalar(select(YanggeAward).where(YanggeAward.work_id == w.id)):
        raise bad_request("已驳回或已授奖的作品不能再审核")
    if body.status == "approved":
        available(db.get(User, w.user_id))
        token = normalize_feed_token(body.feed_token)
        if not body.title.strip() or not token or token == "token/":
            raise bad_request("请填写作品名称和视频号播放凭证")
        w.title, w.cover, w.feed_token = body.title.strip(), body.cover, token
    else:
        if not body.reason.strip():
            raise bad_request("请填写驳回原因")
        w.reason, w.feed_token = body.reason.strip(), None
    w.status, w.reviewer_id = body.status, admin.id
    commit_unique(db, "此播放凭证已用于另一件专题作品")
    return {"status": w.status}


@router.post("/admin/yangge/works/{work_id}/award")
def award(work_id: int, body: Prize, db: DB, admin: CurrentAdmin):
    cfg = campaign.settings(db, public=False, writing=True)
    w = work(db, work_id)
    if w.status != "approved" or not cfg.event(w.period, w.event_key).enabled:
        raise bad_request("仅可为已上架且审核通过的作品授奖")
    if china_day() <= cfg.period(w.period if body.kind == "stage" else 4).end:
        raise bad_request("须在对应赛期或专题结束后授奖")
    if db.get(YanggeAward, (w.id, body.kind)):
        raise bad_request("已发放该类奖励，请勿重复操作")
    author = lock_user(db, w.user_id)
    available(author)
    db.add(YanggeAward(work_id=w.id, admin_id=admin.id, **body.model_dump()))
    if body.flowers:
        apply_delta(db, author, body.flowers, "yangge_award", ref_type="yangge_work", ref_id=w.id,
                    note=cfg.title + " · " + body.title, idem_key=f"yangge:{w.id}:{body.kind}")
    db.commit()
    return {"awarded": True}
