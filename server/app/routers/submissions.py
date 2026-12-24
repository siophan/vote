from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, Json
from sqlalchemy import func, select, case
from app.models import PlaybackError, WorkControl
from app.services.common import insert_ignore
from app.services.images import work_cover_url
from app.services.work_control import blocked_ids, public_filter

from app.deps import DB, CurrentUser, OptionalUser
from app.errors import bad_request, not_found
from app.models import Event, FlowerLedger, Submission, User
from app.routers.common import Pagination
from app.rules import asset_url, normalize_city
from app.schemas import (
    FlowerRulesOut,
    LedgerPage,
    LikeIn,
    LikeOut,
    PublicFlowerRules,
    RankingOut,
    SubmissionIn,
    SubmissionDetail,
    SubmissionOut,
)
from app.services.flower_rules import current_rules
from app.services.seasons import voting_cutoff
from app.services.likes import like_submission, liked_ids, rankable, voting_state
from app.services.presenters import aware, ledger_out, submission_out
from app.services.submissions import (SUBMISSION_NOT_FOUND, create_submission, member_cover_file,
                                      playable_feed_token)

FLOWERS_RETIRED = "送花已升级为点赞，请更新小程序到最新版本"

router = APIRouter(tags=["submissions"])


@router.get("/works/feed")
def public_works(db: DB, order: Literal["latest", "popular"] = "latest", category: str = "", limit: int = 8,
                 season_id: int | None = None, prioritize_recommended: bool = True):
    stmt = rankable(select(Submission).join(Event))
    if season_id is not None:
        stmt = stmt.where(Event.season_id == season_id)
    if category:
        stmt = stmt.where(False)
    if order == "popular" or prioritize_recommended:
        flag = WorkControl.homepage if order == "latest" else WorkControl.popular
        recommended = Submission.id.in_(select(WorkControl.work_id).where(flag))
        stmt = stmt.order_by(case((recommended, 0), else_=1))
    sort = Submission.created_at.desc() if order == "latest" else Submission.like_count.desc()
    works = db.scalars(stmt.order_by(sort, Submission.id.desc()).limit(min(40, max(1, limit)))).unique()
    return [
        {"id": work.id, "title": work.title, "nickname": work.author.nickname, "shares": work.share_count,
         "created_at": aware(work.created_at), "event": work.event.title, "cover_url": (cover := work_cover_url(work)),
         "cover": cover or asset_url(work.event.cover), "likes": work.like_count,
         "feed_token": playable_feed_token(work.feed_token)}
        for work in works
    ]


@router.post("/submissions", response_model=SubmissionOut)
def post_submission(data: SubmissionIn, db: DB, user: CurrentUser) -> SubmissionOut:
    return submission_out(create_submission(db, user, data))


@router.post("/submissions/with-cover", response_model=SubmissionOut)
def post_with_cover(data: Annotated[Json[SubmissionIn], Form()], file: UploadFile,
                    db: DB, user: CurrentUser) -> SubmissionOut:
    return submission_out(create_submission(db, user, data, cover=file.file))


@router.get("/submissions/{submission_id}/cover/{filename}")
def public_cover(submission_id: int, filename: str, db: DB):
    work = db.scalar(select(Submission).where(Submission.id == submission_id, *public_filter()))
    return member_cover_file(work, filename)


@router.get("/submissions/{submission_id}", response_model=SubmissionDetail)
def get_submission(submission_id: int, db: DB, user: OptionalUser) -> SubmissionDetail:
    sub = db.get(Submission, submission_id)
    if sub is None or sub.author.deleted_at is not None:  # 注销: the works go with the account
        raise not_found(SUBMISSION_NOT_FOUND)
    if sub.status != "approved" and (user is None or user.id != sub.user_id):
        raise not_found(SUBMISSION_NOT_FOUND)
    suppressed = db.scalar(blocked_ids().where(WorkControl.work_id == sub.id))
    if suppressed and (not user or user.id != sub.user_id):
        raise not_found(SUBMISSION_NOT_FOUND)
    event_available, reason = voting_state(db, sub, datetime.now(UTC))
    if suppressed or sub.status != "approved":
        event_available, reason = event_available and not suppressed, "该作品暂不能点赞"
    work = submission_out(sub, liked=sub.id in liked_ids(db, user, [sub.id]))
    return SubmissionDetail(**work.model_dump(), share_template=sub.event.share_template or "", event_available=event_available,
                            voting_enabled=reason is None, voting_disabled_reason=reason,
                            voting_ends_at=voting_cutoff(sub.event))


Version = Annotated[str, Field(max_length=24, pattern=r"^(?:[0-9]{1,5}(?:\.[0-9]{1,5}){1,3})?$")]


class PlaybackReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    environment: Literal["release", "trial", "develop", "unknown"]
    platform: Literal["ios", "android", "ohos", "windows", "mac", "devtools", "other"]
    code: str = Field(pattern=r"^(?:-?[0-9]{1,10}|unknown|missing_token)$")
    wechat_version: Version = ""
    app_version: Version = ""


@router.post("/submissions/{submission_id}/playback-error", status_code=204)
def report_playback_error(submission_id: int, data: PlaybackReport, db: DB) -> Response:
    # Guests can watch too. Never persist viewer identity, raw messages or playback tokens.
    visible = db.scalar(select(Submission.id).join(User, Submission.user_id == User.id).where(
        Submission.id == submission_id, Submission.status == "approved",
        User.deleted_at.is_(None), Submission.id.not_in(blocked_ids())))
    if visible is None:
        raise not_found(SUBMISSION_NOT_FOUND)
    now = datetime.now(UTC)
    values = dict(code=data.code, reported_at=now, wechat_version=data.wechat_version, app_version=data.app_version)
    stmt = insert_ignore(db, PlaybackError).values(
        work_id=submission_id, environment=data.environment, platform=data.platform, **values)
    db.execute(stmt.on_conflict_do_update(
        index_elements=["work_id", "environment", "platform"], set_=values,
        where=PlaybackError.reported_at < now - timedelta(seconds=10)))
    db.commit()
    return Response(status_code=204)


@router.post("/submissions/{submission_id}/like", response_model=LikeOut)
def post_like(submission_id: int, db: DB, user: CurrentUser, data: LikeIn | None = None) -> LikeOut:
    result = like_submission(db, user, submission_id, data.from_user_id if data else None)
    return LikeOut(
        already_liked=result.already_liked,
        like_count=result.like_count,
        liker_bonus=result.liker_bonus,
        flower_balance=result.flower_balance,
    )


@router.post("/submissions/{submission_id}/flowers")
def post_flowers(submission_id: int) -> None:
    """Retired flower gifting; old mini-program builds still call it."""
    raise bad_request(FLOWERS_RETIRED)


@router.get("/flowers/ledger", response_model=LedgerPage)
def flower_ledger(db: DB, user: CurrentUser, pg: Annotated[Pagination, Depends()]) -> LedgerPage:
    total = db.scalar(select(func.count()).select_from(FlowerLedger).where(FlowerLedger.user_id == user.id)) or 0
    entries = db.scalars(
        select(FlowerLedger).where(FlowerLedger.user_id == user.id)
        .order_by(FlowerLedger.id.desc()).offset(pg.offset).limit(pg.page_size)
    ).all()
    return LedgerPage(balance=user.flower_balance, debt=user.flower_debt, items=[ledger_out(e) for e in entries], total=total)


@router.get("/flower-rules", response_model=FlowerRulesOut)
def flower_rules(db: DB) -> FlowerRulesOut:
    version_id, rules = current_rules(db)
    return FlowerRulesOut(version=version_id, rules=PublicFlowerRules.model_validate(rules.model_dump(exclude={"risk"})))


@router.get("/rankings", response_model=list[RankingOut])
def rankings(
    db: DB,
    event_id: int | None = None,
    season_id: int | None = None,
    city: str | None = None,
    category: str | None = None,
    limit: int = 20,
) -> list[RankingOut]:
    """Without event_id this is the site-wide popularity list (display only);
    the per-event list is the award ranking."""
    limit = min(100, max(1, limit))
    stmt = rankable(
        select(Submission)
        .join(User, User.id == Submission.user_id)
        .join(Event, Event.id == Submission.event_id)
    )
    if season_id is not None:
        stmt = stmt.where(Event.season_id == season_id)
    if event_id is not None:
        stmt = stmt.where(Submission.event_id == event_id)
    city = normalize_city(city)
    if city:
        stmt = stmt.where(User.city == city)
    if category and category != "全部":
        stmt = stmt.where(False)
    subs = db.scalars(
        stmt.order_by(Submission.like_count.desc(), Submission.id.asc()).limit(limit)
    ).unique().all()
    return [
        RankingOut(
            rank=i + 1,
            submission_id=s.id,
            author_id=s.user_id,
            title=s.title,
            event_title=s.event.title,
            author_nickname=s.author.nickname,
            author_avatar_url=s.author.avatar_url,
            city=s.author.city,
            like_count=s.like_count,
            flower_count=s.like_count,
        )
        for i, s in enumerate(subs)
    ]
