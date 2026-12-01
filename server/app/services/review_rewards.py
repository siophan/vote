"""Flower rewards tied to a submission's review outcome.

Both functions expect the submission row to be locked by the caller
(`lock_submission`); they take the author's lock themselves and never commit.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import FlowerLedger, Submission, User
from app.services.flower_rules import current_rules
from app.services.flowers import award, claw_back
from app.services.invitations import lock_author_for_approval, reward_first_approval
from app.services.ledger import lock_user
from app.services.streaks import add_creation_day, remove_creation_day_if_empty

UPLOAD_REASON = "upload_reward"


def _upload_entries(db: Session, sub: Submission):
    return select(FlowerLedger).where(
        FlowerLedger.reason == UPLOAD_REASON,
        FlowerLedger.ref_type == "submission",
        FlowerLedger.ref_id == sub.id,
    )


def on_approved(db: Session, sub: Submission) -> None:
    """Pay the upload reward, count the upload day toward the streak and settle
    the invitation rewards if this is the author's first approval."""
    author = lock_author_for_approval(db, sub.user_id)
    _pay_upload_reward(db, author, sub)
    add_creation_day(db, author, sub)
    reward_first_approval(db, sub)


def _pay_upload_reward(db: Session, author: User, sub: Submission) -> None:
    """Skipped when this submission already holds the reward or the author's
    daily limit (counted by upload day, not review day) is used up."""
    if sub.upload_rewarded:
        return
    version_id, rules = current_rules(db)
    rewarded = db.scalar(
        select(func.count()).select_from(Submission).where(
            Submission.user_id == sub.user_id,
            Submission.upload_day == sub.upload_day,
            Submission.upload_rewarded.is_(True),
        )
    ) or 0
    if rewarded >= rules.upload.daily_limit:
        return
    # Each re-approval after a clawback needs a fresh key.
    n = (db.scalar(select(func.count()).select_from(_upload_entries(db, sub).subquery())) or 0) + 1
    entry = award(
        db, author, rules.upload.amount, UPLOAD_REASON,
        idem_key=f"upload:{sub.id}:{n}", ref_type="submission", ref_id=sub.id,
        rule_version_id=version_id,
    )
    if entry is not None:
        sub.upload_rewarded = True


def on_unapproved(db: Session, sub: Submission) -> None:
    """Take back the upload reward when an approved submission is rejected and
    drop its upload day from the streak if nothing else backs it (streak
    bonuses already paid are kept)."""
    author = lock_user(db, sub.user_id)
    entry = db.scalars(_upload_entries(db, sub).order_by(FlowerLedger.id.desc()).limit(1)).first()
    if entry is not None:
        claw_back(db, entry, "投稿被驳回")
    sub.upload_rewarded = False
    remove_creation_day_if_empty(db, author, sub.upload_day)
