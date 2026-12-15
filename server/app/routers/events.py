from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.deps import DB, CurrentUser, OptionalUser
from app.models import Event, Submission
from app.rules import GEO_LEVELS, asset_url
from app.routers.common import Pagination
from app.schemas import EnrollOut, EventOut, Page, SubmissionOut, SummaryOut
from app.services.storefront import config
from app.services.seasons import configured_event
from app.services.events import enroll, enrolled_event_ids, get_event_or_404
from app.services.likes import liked_ids, rankable
from app.services.presenters import event_out, submission_out

router = APIRouter(tags=["events"])


@router.get("/categories", deprecated=True)
def list_categories():
    return []


@router.get("/events/summary", response_model=SummaryOut)
def events_summary(db: DB):
    return SummaryOut(event_count=db.scalar(select(func.count()).select_from(Event).where(configured_event())),
                      category_count=0, geo_levels=0)


@router.get("/events", response_model=Page[EventOut])
def list_events(
    db: DB,
    user: OptionalUser,
    pg: Annotated[Pagination, Depends()],
    category: str | None = None,
    featured: Annotated[bool, Query()] = False,
) -> Page[EventOut]:
    stmt = select(Event).where(configured_event())  # the programme and regular events; zones are under /zones
    if featured:
        stmt = stmt.where(Event.featured.is_(True))
    if category and category != "全部":
        stmt = stmt.where(Event.category == category)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    stmt = stmt.order_by(Event.season_id,Event.sort_order,Event.id).offset(pg.offset).limit(pg.page_size)
    events = db.scalars(stmt).unique().all()
    mine = enrolled_event_ids(db, user, [e.id for e in events])
    flowers = config(db)["flower_enabled"]
    return Page(items=[event_out(e, e.id in mine, flower_enabled=flowers) for e in events], total=total)


@router.get("/events/{event_id}", response_model=EventOut)
def get_event(event_id: int, db: DB, user: OptionalUser) -> EventOut:
    event = get_event_or_404(db, event_id)
    return event_out(event, event.id in enrolled_event_ids(db, user, [event.id]), flower_enabled=config(db)["flower_enabled"])


@router.post("/events/{event_id}/enroll", response_model=EnrollOut)
def enroll_event(event_id: int, db: DB, user: CurrentUser) -> EnrollOut:
    event = get_event_or_404(db, event_id)
    first, bonus = enroll(db, user, event)
    db.commit()
    db.refresh(event)
    db.refresh(user)
    return EnrollOut(enrolled=True, first_time=first, bonus=bonus, participant_count=event.participant_count,
                     flower_balance=user.flower_balance)


@router.get("/events/{event_id}/submissions", response_model=Page[SubmissionOut])
def event_submissions(
    event_id: int, db: DB, user: OptionalUser, pg: Annotated[Pagination, Depends()]
) -> Page[SubmissionOut]:
    """The event's award ranking: valid likes desc, then earliest first."""
    event = get_event_or_404(db, event_id)
    stmt = rankable(select(Submission).where(Submission.event_id == event.id))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    subs = db.scalars(
        stmt.order_by(Submission.like_count.desc(), Submission.id.asc())
        .offset(pg.offset).limit(pg.page_size)
    ).unique().all()
    mine = liked_ids(db, user, [s.id for s in subs])
    return Page(
        items=[submission_out(s, liked=s.id in mine, rank=pg.offset + i + 1) for i, s in enumerate(subs)],
        total=total,
    )
