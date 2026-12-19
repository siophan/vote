"""The `/me/flowers/summary` payload (spec §6)."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import CreationDay, DailyCheckin, FlowerLedger, Invitation, Submission, User
from app.rules import china_day
from app.schemas import (
    FlowerSummaryOut,
    InviteSummaryOut,
    StreakSummaryOut,
    TodaySummaryOut,
)
from app.services.flower_rules import current_rules
from app.services.streaks import current_streak


def flower_summary(db: Session, user: User) -> FlowerSummaryOut:
    day = china_day()
    _, rules = current_rules(db)
    checked_in = db.get(DailyCheckin, (user.id, day)) is not None
    uploads = db.scalar(
        select(func.count()).select_from(Submission).where(
            Submission.user_id == user.id, Submission.upload_day == day, Submission.upload_rewarded.is_(True)
        )
    ) or 0
    liker_flowers = db.scalar(
        select(func.coalesce(func.sum(FlowerLedger.delta), 0)).where(
            FlowerLedger.user_id == user.id,
            FlowerLedger.reason == "like_given",
            FlowerLedger.idem_key.like(f"liker:{user.id}:{day}:%"),
        )
    ) or 0

    days = current_streak(db, user.id, day)
    last_day = db.scalar(select(func.max(CreationDay.day)).where(CreationDay.user_id == user.id))
    cycle = rules.streak.cycle_days
    next_pos = days + 1
    next_bonus = rules.streak.day_bonus.get(str((next_pos - 1) % cycle + 1), 0)

    counts = dict(db.execute(
        select(Invitation.status, func.count()).where(Invitation.inviter_id == user.id)
        .group_by(Invitation.status)
    ).all())
    return FlowerSummaryOut(
        balance=user.flower_balance,
        debt=user.flower_debt,
        today=TodaySummaryOut(
            checked_in=checked_in, uploads_rewarded=uploads, upload_limit=rules.upload.daily_limit,
            liker_flowers=liker_flowers, liker_cap=rules.like.liker_daily_cap,
        ),
        streak=StreakSummaryOut(
            days=days, cycle_day=(days - 1) % cycle + 1 if days else 0, next_bonus=next_bonus,
            today_counted=last_day == day,
        ),
        invites=InviteSummaryOut(capped=counts.get("capped", 0), skipped=counts.get("skipped", 0), pending=counts.get("pending", 0), rewarded=counts.get("rewarded", 0)),
    )
