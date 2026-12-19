"""Operator APIs for the flower-points system (spec §6「运营后台」): reward
rules, like review (void / restore with clawback and re-award), risk flags,
account freezing, invitations and debt."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from app.deps import DB, CurrentAdmin, get_current_admin
from app.errors import not_found
from app.models import FlowerRuleVersion, Invitation, Like, Submission, User
from app.routers.admin import PG, _page, _user_or_404, user_admin_out
from app.schemas import (
    AdminInvitationOut,
    AdminLikeOut,
    AdminUserOut,
    FlowerRulesIn,
    FlowerRuleVersionOut,
    FreezeIn,
    InvalidateInvitationIn,
    InvalidateLikesIn,
    InvalidateLikesOut,
    Page,
    RestoreLikesIn,
    RestoreLikesOut,
    RiskSubmissionOut,
    SubmissionOut,
    UserRefOut,
    WaiveDebtIn,
)
from app.services.flower_rules import FlowerRules, save_rules
from app.services.invitations import invalidate_invitation
from app.services.ledger import waive_debt
from app.services.likes import invalidate_likes, restore_likes
from app.services.presenters import aware, submission_out
from app.services.submissions import SUBMISSION_NOT_FOUND, lock_submission
from app.services.users import freeze_user

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(get_current_admin)])

LIKE_STATUSES = {"valid", "invalid"}
INVITATION_STATUSES = {"pending", "rewarded", "invalid", "capped", "skipped"}
INVITATION_NOT_FOUND = "邀请记录不存在"


# ---------- rules ----------


def _version_out(row: FlowerRuleVersion) -> FlowerRuleVersionOut:
    return FlowerRuleVersionOut(
        version=row.id, rules=FlowerRules.model_validate(row.rules), note=row.note,
        created_at=aware(row.created_at), created_by=row.created_by,
    )


@router.get("/flower-rules", response_model=FlowerRuleVersionOut)
def admin_get_rules(db: DB) -> FlowerRuleVersionOut:
    row = db.scalars(select(FlowerRuleVersion).order_by(FlowerRuleVersion.id.desc()).limit(1)).one()
    return _version_out(row)


@router.put("/flower-rules", response_model=FlowerRuleVersionOut)
def admin_put_rules(data: FlowerRulesIn, db: DB, me: CurrentAdmin) -> FlowerRuleVersionOut:
    row = save_rules(db, data.rules, data.note, me.id)
    db.commit()
    db.refresh(row)
    return _version_out(row)


@router.get("/flower-rules/versions", response_model=Page[FlowerRuleVersionOut])
def admin_rule_versions(db: DB, pg: PG) -> Page[FlowerRuleVersionOut]:
    rows, total = _page(db, select(FlowerRuleVersion), pg, FlowerRuleVersion.id.desc())
    return Page(items=[_version_out(r) for r in rows], total=total)


# ---------- likes ----------


def _like_out(like: Like, nickname: str) -> AdminLikeOut:
    return AdminLikeOut(
        id=like.id, user=UserRefOut(id=like.user_id, nickname=nickname), sharer_id=like.sharer_id,
        status=like.status, invalid_reason=like.invalid_reason, created_at=aware(like.created_at),
    )


@router.get("/submissions/{submission_id}/likes", response_model=Page[AdminLikeOut])
def admin_submission_likes(submission_id: int, db: DB, pg: PG, status: str = "") -> Page[AdminLikeOut]:
    if db.get(Submission, submission_id) is None:
        raise not_found(SUBMISSION_NOT_FOUND)
    stmt = select(Like).where(Like.submission_id == submission_id)
    if status in LIKE_STATUSES:
        stmt = stmt.where(Like.status == status)
    likes, total = _page(db, stmt, pg, Like.id.desc())
    names = dict(db.execute(select(User.id, User.nickname).where(User.id.in_({lk.user_id for lk in likes}))).all())
    return Page(items=[_like_out(lk, names[lk.user_id]) for lk in likes], total=total)


@router.post("/likes/invalidate", response_model=InvalidateLikesOut)
def admin_invalidate_likes(data: InvalidateLikesIn, db: DB) -> InvalidateLikesOut:
    invalidated, clawed = invalidate_likes(
        db, like_ids=data.like_ids, user_id=data.user_id, since=data.since, until=data.until, reason=data.reason,
    )
    db.commit()
    return InvalidateLikesOut(invalidated=invalidated, clawed_back=clawed)


@router.post("/likes/restore", response_model=RestoreLikesOut)
def admin_restore_likes(data: RestoreLikesIn, db: DB) -> RestoreLikesOut:
    restored = restore_likes(db, data.like_ids, data.reason)
    db.commit()
    return RestoreLikesOut(restored=restored)


# ---------- risk ----------


@router.get("/risk/submissions", response_model=Page[RiskSubmissionOut])
def admin_risk_submissions(db: DB, pg: PG) -> Page[RiskSubmissionOut]:
    stmt = select(Submission).where(Submission.risk_flag.is_(True))
    subs, total = _page(db, stmt, pg, Submission.id.desc())
    since = datetime.now(UTC) - timedelta(hours=1)
    recent = dict(db.execute(
        select(Like.submission_id, func.count())
        .where(Like.submission_id.in_([s.id for s in subs]), Like.status == "valid", Like.created_at >= since)
        .group_by(Like.submission_id)
    ).all())
    return Page(
        items=[RiskSubmissionOut(**submission_out(s, private=True).model_dump(), likes_last_hour=recent.get(s.id, 0)) for s in subs],
        total=total,
    )


@router.post("/risk/submissions/{submission_id}/clear", response_model=SubmissionOut)
def admin_clear_risk(submission_id: int, db: DB) -> SubmissionOut:
    sub = lock_submission(db, submission_id)
    sub.risk_flag = False
    db.commit()
    db.refresh(sub)
    return submission_out(sub, private=True)


# ---------- users ----------


@router.post("/users/{user_id}/freeze", response_model=AdminUserOut)
def admin_freeze_user(user_id: int, data: FreezeIn, db: DB) -> AdminUserOut:
    _user_or_404(db, user_id)
    user = freeze_user(db, user_id, data.frozen, data.reason)
    db.commit()
    db.refresh(user)
    return user_admin_out(db, user)


@router.post("/users/{user_id}/debt/waive", response_model=AdminUserOut)
def admin_waive_debt(user_id: int, data: WaiveDebtIn, db: DB) -> AdminUserOut:
    _user_or_404(db, user_id)
    user = waive_debt(db, user_id, data.note)
    db.commit()
    db.refresh(user)
    return user_admin_out(db, user)


# ---------- invitations ----------


def _invitation_out(db: DB, inv: Invitation) -> AdminInvitationOut:
    inviter, invitee = db.get(User, inv.inviter_id), db.get(User, inv.invitee_id)
    return AdminInvitationOut(
        inviter=UserRefOut(id=inviter.id, nickname=inviter.nickname),
        invitee=UserRefOut(id=invitee.id, nickname=invitee.nickname),
        status=inv.status, first_submission_id=inv.first_submission_id,
        created_at=aware(inv.created_at),
        rewarded_at=aware(inv.rewarded_at) if inv.rewarded_at else None,
    )


@router.get("/invitations", response_model=Page[AdminInvitationOut])
def admin_invitations(db: DB, pg: PG, inviter_id: int | None = None, status: str = "") -> Page[AdminInvitationOut]:
    stmt = select(Invitation)
    if inviter_id is not None:
        stmt = stmt.where(Invitation.inviter_id == inviter_id)
    if status in INVITATION_STATUSES:
        stmt = stmt.where(Invitation.status == status)
    rows, total = _page(db, stmt, pg, Invitation.created_at.desc(), Invitation.invitee_id.desc())
    return Page(items=[_invitation_out(db, inv) for inv in rows], total=total)


@router.post("/invitations/{invitee_id}/invalidate", response_model=AdminInvitationOut)
def admin_invalidate_invitation(invitee_id: int, data: InvalidateInvitationIn, db: DB) -> AdminInvitationOut:
    try:
        inv = invalidate_invitation(db, invitee_id, data.reason)
    except LookupError:
        raise not_found(INVITATION_NOT_FOUND) from None
    db.commit()
    db.refresh(inv)
    return _invitation_out(db, inv)
