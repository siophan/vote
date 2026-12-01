from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from app.deps import DB, CurrentUser, OptionalUser
from app.errors import bad_request, not_found
from app.models import Category, Event, FlowerLedger, Submission, User
from app.routers.common import Pagination
from app.rules import normalize_city
from app.schemas import (
    FlowerRulesOut,
    LedgerPage,
    LikeIn,
    LikeOut,
    PublicFlowerRules,
    RankingOut,
    SubmissionIn,
    SubmissionOut,
)
from app.services.flower_rules import current_rules
from app.services.likes import like_submission, liked_ids, rankable
from app.services.presenters import ledger_out, submission_out
from app.services.submissions import SUBMISSION_NOT_FOUND, create_submission

FLOWERS_RETIRED = "送花已升级为点赞，请更新小程序到最新版本"

router = APIRouter(tags=["submissions"])


@router.post("/submissions", response_model=SubmissionOut)
def post_submission(data: SubmissionIn, db: DB, user: CurrentUser) -> SubmissionOut:
    return submission_out(create_submission(db, user, data))


@router.get("/submissions/{submission_id}", response_model=SubmissionOut)
def get_submission(submission_id: int, db: DB, user: OptionalUser) -> SubmissionOut:
    sub = db.get(Submission, submission_id)
    if sub is None or (sub.status != "approved" and (user is None or user.id != sub.user_id)):
        raise not_found(SUBMISSION_NOT_FOUND)
    return submission_out(sub, liked=sub.id in liked_ids(db, user, [sub.id]))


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
    if event_id is not None:
        stmt = stmt.where(Submission.event_id == event_id)
    city = normalize_city(city)
    if city:
        stmt = stmt.where(User.city == city)
    if category and category != "全部":
        stmt = stmt.join(Category, Category.id == Event.category_id).where(Category.name == category)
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
