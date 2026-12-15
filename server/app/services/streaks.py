"""Consecutive creation-day streaks (by upload day, not review day).

A `creation_days` row exists for each Beijing day on which the user has an
approved submission. Rewards only ever grow: a run of consecutive days is
topped up to what its streak positions are worth now (counting what its days
already hold, see `recompute_from`), and nothing is ever taken back.

Callers must hold the lock on the user (`lock_user`): it serialises every
change to that user's creation days. Nothing here commits.
"""

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import CreationDay, FlowerLedger, Submission, User
from app.services.flower_rules import current_rules, streak_target
from app.services.flowers import award

STREAK_REASON = "streak_bonus"
ONE_DAY = timedelta(days=1)


def add_creation_day(db: Session, user: User, sub: Submission) -> None:
    """Count `sub`'s upload day (once per day) and top up the streak from it."""
    day = sub.upload_day
    if db.get(CreationDay, (user.id, day)) is None:
        db.add(CreationDay(
            user_id=user.id, day=day, submission_id=sub.id, streak_pos=1,
            awarded=_paid_for_day(db, user.id, day),
        ))
        db.flush()
    recompute_from(db, user, day)


def _paid_for_day(db: Session, user_id: int, day: date) -> int:
    """Streak bonus already paid for `day` before its row was deleted, so a
    re-added day is only topped up, never paid from zero again."""
    return db.scalar(
        select(func.coalesce(func.sum(FlowerLedger.delta), 0)).where(
            FlowerLedger.user_id == user_id,
            FlowerLedger.reason == STREAK_REASON,
            FlowerLedger.idem_key.like(f"streak:{user_id}:{day}:%"),
        )
    )


def remove_creation_day_if_empty(db: Session, user: User, day: date) -> None:
    """Drop `day` once no approved submission backs it, and renumber the days
    after it. Bonuses already paid stay paid."""
    db.flush()  # the caller's status change must be visible to the query below
    row = db.get(CreationDay, (user.id, day))
    if row is None:
        return
    still_approved = db.scalars(
        select(Submission.id).where(
            Submission.user_id == user.id,
            Submission.upload_day == day,
            Submission.status == "approved",
        ).order_by(Submission.id)
    ).all()
    if still_approved:
        if row.submission_id not in still_approved:
            row.submission_id = still_approved[0]
        return
    db.delete(row)
    db.flush()
    recompute_from(db, user, day + ONE_DAY)


def recompute_from(db: Session, user: User, day: date) -> None:
    """Renumber `day` and the consecutive days after it, then top up the whole
    run (the consecutive days containing `day`) to what its positions are
    worth. Never claws back.

    The run, not each day, is reconciled: when positions shift (an earlier
    day approved late, a middle day rejected and re-approved) a day may keep
    more than its new position is worth, e.g. the cycle bonus paid at pos 7
    stays on a day that is now pos 8. That surplus counts towards the run, so
    the day now at pos 7 is not paid the cycle bonus a second time.
    """
    rows = db.scalars(
        select(CreationDay).where(CreationDay.user_id == user.id, CreationDay.day >= day).order_by(CreationDay.day)
    ).all()
    if not rows or rows[0].day != day:
        return
    prev = db.get(CreationDay, (user.id, day - ONE_DAY))
    pos = prev.streak_pos if prev is not None else 0
    run_start = day - ONE_DAY * pos
    earlier = db.scalars(
        select(CreationDay).where(
            CreationDay.user_id == user.id, CreationDay.day >= run_start, CreationDay.day < day,
        ).order_by(CreationDay.day)
    ).all() if pos else []
    version_id, rules = current_rules(db)
    renumbered: list[CreationDay] = []
    expected = day
    for row in rows:
        if row.day != expected:
            break
        pos += 1
        row.streak_pos = pos
        renumbered.append(row)
        expected += ONE_DAY

    run = earlier + renumbered
    owed = sum(streak_target(r.streak_pos, rules.streak) - r.awarded for r in run)
    # Pay the days just renumbered first (the day being added, or the ones
    # whose position changed), then any earlier day still short.
    for row in renumbered + earlier:
        if owed <= 0:
            break
        pay = min(streak_target(row.streak_pos, rules.streak) - row.awarded, owed)
        if pay <= 0:
            continue
        # The key names the level `awarded` reaches; it only grows for a day
        # (a re-added day starts from what the ledger already paid it), so
        # keys stay unique. None means a frozen user (the bonus is forfeited)
        # or an already-used key; either way nothing more is owed for it.
        award(
            db, user, pay, STREAK_REASON,
            idem_key=f"streak:{user.id}:{row.day}:{row.awarded + pay}",
            ref_type="submission", ref_id=row.submission_id, rule_version_id=version_id,
        )
        row.awarded += pay
        owed -= pay
    db.flush()


def current_streak(db: Session, user_id: int, today: date) -> int:
    """Streak length if the last creation day is today or yesterday, else 0."""
    last = db.scalars(
        select(CreationDay).where(CreationDay.user_id == user_id).order_by(CreationDay.day.desc()).limit(1)
    ).first()
    if last is None or last.day not in (today, today - ONE_DAY):
        return 0
    return last.streak_pos
