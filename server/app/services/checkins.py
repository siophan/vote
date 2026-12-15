"""Daily check-in: the first call on a Beijing day pays `checkin.amount`."""

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.models import DailyCheckin, User
from app.rules import china_day
from app.services.common import insert_ignore
from app.services.flower_rules import current_rules
from app.services.flowers import award
from app.services.ledger import lock_user


def checkin(db: Session, user: User) -> int:
    """Pay today's check-in reward once; returns the amount paid (0 on a
    repeat call, a frozen account or a zero-amount rule). A frozen account's
    call records nothing. Commits."""
    day = china_day()
    locked = lock_user(db, user.id)  # serialises same-user calls
    if locked.frozen:
        # Nothing is paid while frozen, and nothing is recorded either: the day
        # stays open, so unfreezing later the same day can still check in.
        # Days spent frozen are never paid afterwards.
        db.commit()
        db.refresh(user)
        return 0
    first = db.execute(
        insert_ignore(db, DailyCheckin)
        .values(user_id=user.id, day=day, created_at=datetime.now(UTC))
        .on_conflict_do_nothing(index_elements=["user_id", "day"])
        .returning(DailyCheckin.user_id)
    ).scalar_one_or_none()
    bonus = 0
    if first is not None:
        version_id, rules = current_rules(db)
        paid = award(
            db, locked, rules.checkin.amount, "checkin",
            idem_key=f"checkin:{user.id}:{day}", ref_type="user", ref_id=user.id,
            rule_version_id=version_id,
        )
        bonus = paid.delta if paid is not None else 0
    db.commit()
    db.refresh(user)
    return bonus
