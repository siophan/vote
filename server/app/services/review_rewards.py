"""Flower rewards tied to a submission's review outcome.

Both functions expect the submission row to be locked by the caller
(`lock_submission`); they take the author's lock themselves and never commit.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import FlowerLedger, Submission
from app.services.flower_rules import current_rules
from app.services.flowers import award, claw_back
from app.services.ledger import lock_user

UPLOAD_REASON = "upload_reward"


def _upload_entries(db: Session, sub: Submission):
    return select(FlowerLedger).where(
        FlowerLedger.reason == UPLOAD_REASON,
        FlowerLedger.ref_type == "submission",
        FlowerLedger.ref_id == sub.id,
    )


def on_approved(db: Session, sub: Submission) -> None:
    """Pay the upload reward, unless this submission already holds one or the
    author's daily limit (counted by upload day, not review day) is used up."""
    if sub.upload_rewarded:
        return
    author = lock_user(db, sub.user_id)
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
    """Take back the upload reward when an approved submission is rejected."""
    lock_user(db, sub.user_id)
    entry = db.scalars(_upload_entries(db, sub).order_by(FlowerLedger.id.desc()).limit(1)).first()
    if entry is not None:
        claw_back(db, entry, "投稿被驳回")
    sub.upload_rewarded = False
