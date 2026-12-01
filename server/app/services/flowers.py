"""Reward layer on top of `apply_delta`: idempotent awards and clawbacks.

Every reward is keyed by an `idem_key` (unique on `flower_ledger`), so the
same reward is never paid twice, even under concurrent requests. Callers
must hold the row lock on the user (`lock_user` / `lock_users`) and commit
the surrounding transaction themselves.
"""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import FlowerLedger, User
from app.services.ledger import apply_delta


def find_award(db: Session, idem_key: str) -> FlowerLedger | None:
    return db.scalars(select(FlowerLedger).where(FlowerLedger.idem_key == idem_key)).first()


def award(
    db: Session,
    user: User,
    amount: int,
    reason: str,
    *,
    idem_key: str,
    ref_type: str,
    ref_id: int,
    rule_version_id: int,
) -> FlowerLedger | None:
    """Pay `amount` flowers (and as much growth) once per `idem_key`.

    Returns the ledger row, or None when nothing was paid: frozen user,
    non-positive amount, or the key was already used.
    """
    if user.frozen or amount <= 0:
        return None
    if find_award(db, idem_key) is not None:
        return None
    # A concurrent award with the same key loses on the unique constraint.
    # The SAVEPOINT keeps that failure from aborting the caller's transaction
    # (PostgreSQL refuses further statements in an aborted transaction).
    try:
        with db.begin_nested():
            return apply_delta(
                db, user, amount, reason,
                ref_type=ref_type, ref_id=ref_id, growth=amount,
                idem_key=idem_key, rule_version_id=rule_version_id,
            )
    except IntegrityError:
        # Only a lost race on idem_key counts as "already awarded"; any other
        # integrity failure (bad FK, CHECK) is a bug and must surface.
        if db.scalar(select(FlowerLedger.id).where(FlowerLedger.idem_key == idem_key)) is not None:
            return None
        raise


def claw_back(db: Session, entry: FlowerLedger, note: str) -> int:
    """Take back a reward. Deducts what the balance covers, books the rest
    as `flower_debt` (repaid by later positive deltas) and leaves growth
    alone. Returns the amount clawed back, or 0 if `entry` was already
    clawed back. The caller must hold the lock on `entry.user_id`."""
    if entry.delta <= 0:
        raise ValueError(f"cannot claw back non-positive ledger entry {entry.id}")
    idem_key = f"claw:{entry.id}"
    if find_award(db, idem_key) is not None:
        return 0
    user = db.get(User, entry.user_id)
    deducted = min(user.flower_balance, entry.delta)
    apply_delta(db, user, -deducted, "clawback", ref_type="ledger", ref_id=entry.id, idem_key=idem_key, note=note)
    user.flower_debt += entry.delta - deducted
    db.flush()
    return entry.delta
