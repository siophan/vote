"""Flower balance changes. Every change goes through `apply_delta`, which
writes a ledger row and refuses to drive a balance negative.

Callers must hold a row lock on the user (see `lock_user` / `lock_users`)
and commit the surrounding transaction themselves.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import bad_request
from app.models import FlowerLedger, User

INSUFFICIENT_BALANCE = "小红花余额不足"


def lock_user(db: Session, user_id: int) -> User:
    # key_share=True is PG `FOR NO KEY UPDATE`: still exclusive between
    # lockers, but compatible with the FOR KEY SHARE that inserting a child
    # row (a like, a ledger entry) already took on this user. Plain FOR UPDATE
    # would deadlock against it. Primary keys are never updated.
    user = db.scalars(
        select(User).where(User.id == user_id)
        .with_for_update(key_share=True).execution_options(populate_existing=True)
    ).one()
    return user


def lock_users(db: Session, *user_ids: int) -> dict[int, User]:
    """Lock several users in ascending id order (avoids lock-order deadlocks)."""
    locked = {}
    for uid in sorted(set(user_ids)):
        locked[uid] = lock_user(db, uid)
    return locked


def apply_delta(
    db: Session,
    user: User,
    delta: int,
    reason: str,
    *,
    ref_type: str | None = None,
    ref_id: int | None = None,
    growth: int = 0,
    idem_key: str | None = None,
    rule_version_id: int | None = None,
    note: str | None = None,
) -> FlowerLedger:
    """Write one ledger row and return it. A positive delta for a user with
    outstanding `flower_debt` is followed by a `debt_repay` row that takes
    back as much of the debt as the new balance covers."""
    new_balance = user.flower_balance + delta
    if new_balance < 0:
        raise bad_request(INSUFFICIENT_BALANCE)
    user.flower_balance = new_balance
    if growth:
        user.growth_value = user.growth_value + growth
    entry = FlowerLedger(
        user_id=user.id,
        delta=delta,
        reason=reason,
        balance_after=new_balance,
        ref_type=ref_type,
        ref_id=ref_id,
        idem_key=idem_key,
        rule_version_id=rule_version_id,
        note=note,
    )
    db.add(entry)
    db.flush()
    if delta > 0 and user.flower_debt > 0:
        _repay_debt(db, user, entry)
    return entry


def _repay_debt(db: Session, user: User, source: FlowerLedger) -> None:
    repay = min(user.flower_debt, user.flower_balance)
    if repay <= 0:
        return
    user.flower_balance -= repay
    user.flower_debt -= repay
    db.add(
        FlowerLedger(
            user_id=user.id,
            delta=-repay,
            reason="debt_repay",
            balance_after=user.flower_balance,
            ref_type="ledger",
            ref_id=source.id,
        )
    )
    db.flush()


def waive_debt(db: Session, user_id: int, note: str) -> User:
    """Forgive a user's whole `flower_debt`, recorded as a `delta = 0`
    `admin_adjust` row whose note says how much was waived. No-op when
    nothing is owed. Does not commit."""
    user = lock_user(db, user_id)
    owed = user.flower_debt
    if owed > 0:
        apply_delta(db, user, 0, "admin_adjust", note=f"豁免欠款 {owed} 朵：{note}")
        user.flower_debt = 0
        db.flush()
    return user
