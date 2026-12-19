"""Invitations: binding at signup, rewards on the invitee's first approval,
and operator invalidation (which claws the rewards back)."""

import hashlib
import hmac
from datetime import UTC, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import FlowerLedger, Invitation, Submission, User
from app.services.common import insert_ignore
from app.services.flower_rules import current_rules
from app.services.flowers import award, claw_back, find_award
from app.services.ledger import lock_user, lock_users


def deleted_openid_prefix(openid: str) -> str:
    """What a deleted account's openid becomes, minus its id: a keyed hash, so the WeChat account
    cannot be read back, yet signing up again with it is recognised (no second invite reward)."""
    s = get_settings()
    key = s.DELETED_ID_KEY or s.JWT_SECRET  # see Settings.DELETED_ID_KEY: must never change
    digest = hmac.new(key.encode(), openid.encode(), hashlib.sha256).hexdigest()[:32]
    return f"deleted:{digest}:"


def bind_invitation(db: Session, invitee: User, from_user_id: int | None) -> None:
    """Record who invited a freshly created user. Call only for the request
    that created the user. Unknown, self and frozen inviters are ignored."""
    if from_user_id is None or from_user_id == invitee.id:
        return
    if db.scalar(select(User.id).where(User.openid.like(deleted_openid_prefix(invitee.openid) + "%")).limit(1)):
        return  # this WeChat account deleted an earlier account: it is nobody's new invitee
    inviter = db.get(User, from_user_id)
    if inviter is None or inviter.frozen or inviter.deleted_at is not None:
        return
    db.execute(
        insert_ignore(db, Invitation)
        .values(invitee_id=invitee.id, inviter_id=inviter.id, status="pending")
        .on_conflict_do_nothing(index_elements=["invitee_id"])
    )
    db.commit()


def finish_signup_invitation(db: Session, uid: int, ticket: str, sender: int | None) -> None:
    from app.security import valid_signup_ticket

    if not sender or sender >= uid or not valid_signup_ticket(ticket, uid):
        return
    user = lock_user(db, uid)
    if user.deleted_at or user.frozen or db.get(Invitation, uid):
        return
    if db.scalar(select(Submission.id).where(Submission.user_id == uid).limit(1)):
        return
    bind_invitation(db, user, sender)


def lock_author_for_approval(db: Session, author_id: int) -> User:
    """Lock the author, plus the inviter when a pending invitation exists, in
    ascending id order (the inviter always signed up first, so has the lower
    id). Taking both up front keeps the order consistent with other
    multi-user lockers; `reward_first_approval` then finds both held."""
    inviter_id = db.scalar(
        select(Invitation.inviter_id).where(Invitation.invitee_id == author_id, Invitation.status == "pending")
    )
    if inviter_id is None:
        return lock_user(db, author_id)
    return lock_users(db, inviter_id, author_id)[author_id]


def reward_first_approval(db: Session, sub: Submission) -> None:
    """Pay the direct inviter when the invitee's first submission is approved.
    The caller holds the submission lock and has set `sub.status`; never commits."""
    inv = db.scalars(
        select(Invitation)
        .where(Invitation.invitee_id == sub.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if inv is None or inv.status != "pending":
        return
    if sub.author.frozen or sub.author.deleted_at is not None:
        return  # a frozen (e.g. for fake likes) or deleted invitee earns nobody a reward
    other_approved = db.scalar(
        select(Submission.id).where(
            Submission.user_id == sub.user_id, Submission.status == "approved", Submission.id != sub.id
        ).limit(1)
    )
    if other_approved is not None:
        return
    locked = lock_users(db, inv.inviter_id, inv.invitee_id)
    inviter, invitee = locked[inv.inviter_id], locked[inv.invitee_id]
    version_id, rules = current_rules(db)
    # The inviter row is locked above. Count original credits even if later reversed.
    now = datetime.now(UTC)
    start = now.astimezone(timezone(timedelta(hours=8))).replace(
        hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    used = db.scalar(select(func.count()).select_from(FlowerLedger).where(
        FlowerLedger.user_id == inviter.id, FlowerLedger.reason == "invite_reward",
        FlowerLedger.created_at >= start, FlowerLedger.created_at < start + timedelta(days=1)))
    inv.first_submission_id = sub.id
    if used >= rules.invite.daily_limit:
        inv.status = "capped"
    else:
        key = f"invite:{inv.invitee_id}"
        entry = award(
            db, inviter, rules.invite.inviter, "invite_reward",
            idem_key=key, ref_type="user", ref_id=inv.invitee_id,
            rule_version_id=version_id,
        )
        paid = entry or find_award(db, key)
        if paid:
            inv.status, inv.rewarded_at = "rewarded", now if entry else paid.created_at
        else:
            # Nothing was paid (the inviter is frozen). This is not an operator
            # invalidation, so keep it distinguishable and still voidable.
            inv.status = "skipped"
    db.flush()


def invalidate_invitation(db: Session, invitee_id: int, reason: str) -> Invitation:
    """Void an invitation and claw back whatever it paid. Does not commit."""
    inv = db.get(Invitation, invitee_id)
    if inv is None:
        raise LookupError(f"no invitation for invitee {invitee_id}")
    lock_users(db, inv.inviter_id, inv.invitee_id)
    db.refresh(inv)
    if inv.status == "invalid":
        return inv
    entries = db.scalars(
        select(FlowerLedger).where(
            FlowerLedger.idem_key.in_([f"invite:{invitee_id}", f"invitee:{invitee_id}"])
        )
    ).all()
    for entry in entries:
        claw_back(db, entry, f"邀请作废：{reason}")
    inv.status = "invalid"
    db.flush()
    return inv
