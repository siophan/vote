from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.errors import bad_request, not_found
from app.models import Enrollment, Event, User
from app.services.common import insert_ignore
from app.services.ledger import lock_user
from app.services.seasons import check_registration, visible_event

EVENT_NOT_FOUND = "赛事不存在"


def get_event_or_404(db: Session, event_id: int) -> Event:
    event = db.scalar(select(Event).where(Event.id == event_id, visible_event()))
    if event is None:
        raise not_found(EVENT_NOT_FOUND)
    return event


def enrolled_event_ids(db: Session, user: User | None, event_ids: list[int] | None = None) -> set[int]:
    if user is None:
        return set()
    stmt = select(Enrollment.event_id).where(Enrollment.user_id == user.id)
    if event_ids is not None:
        stmt = stmt.where(Enrollment.event_id.in_(event_ids))
    return set(db.scalars(stmt))


def lock_event(db: Session, event_id: int) -> Event:
    # Take the counter lock before user locks, and both before child inserts.
    # Otherwise the FK key-share on User can block deletion's openid update.
    event = db.scalar(select(Event).where(Event.id == event_id, visible_event())
                      .with_for_update(of=Event, key_share=True).execution_options(populate_existing=True))
    if event is None:
        raise not_found(EVENT_NOT_FOUND)
    return event


def enroll(db: Session, user: User, event: Event) -> tuple[bool, int]:
    """Enroll `user` in `event`. Returns (first_time, bonus); bonus is always 0
    (enrollment no longer earns flowers). Only the first enrollment counts
    towards participant_count. Does not commit."""
    event = lock_event(db, event.id)
    author = lock_user(db, user.id)
    if author.deleted_at or author.frozen:
        raise bad_request("账号已停用，暂不能报名或投稿")
    check_registration(db, event)
    stmt = (
        insert_ignore(db, Enrollment)
        .values(user_id=user.id, event_id=event.id)
        .on_conflict_do_nothing(index_elements=["user_id", "event_id"])
        .returning(Enrollment.id)
    )
    enrollment_id = db.execute(stmt).scalar_one_or_none()
    if enrollment_id is not None:
        db.execute(
            update(Event)
            .where(Event.id == event.id)
            .values(participant_count=Event.participant_count + 1)
            .execution_options(synchronize_session=False)
        )
        db.refresh(event)
    return enrollment_id is not None, 0
