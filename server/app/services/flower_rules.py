"""Operator-tunable flower reward rules, stored as append-only versions."""

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import FlowerRuleVersion

Amount = Field(ge=0, le=1000)


class UploadRules(BaseModel):
    amount: int = Amount
    daily_limit: int = Field(ge=1)


class StreakRules(BaseModel):
    day_bonus: dict[str, int]  # "1".."cycle_days" -> flowers
    cycle_days: int = Field(ge=1)
    cycle_bonus: int = Amount

    @model_validator(mode="after")
    def _check_day_bonus(self) -> "StreakRules":
        for key, value in self.day_bonus.items():
            if not (key.isascii() and key.isdigit() and 1 <= int(key) <= self.cycle_days):
                raise ValueError(f"day_bonus key {key!r} must be an integer in 1..{self.cycle_days}")
            if not 0 <= value <= 1000:
                raise ValueError(f"day_bonus[{key}] must be in 0..1000")
        return self


class InviteRules(BaseModel):
    inviter: int = Amount
    invitee_first: int = Amount
    daily_limit: int = Field(default=3, ge=1, le=3)


class LikeRules(BaseModel):
    owner: int = Amount
    liker_every: int = Field(ge=1)
    liker_amount: int = Amount
    liker_daily_cap: int = Field(ge=0)
    work_cap: int = Field(ge=0, le=1000)


class ShareRules(BaseModel):
    amount: int = Amount


class CheckinRules(BaseModel):
    amount: int = Amount


class RiskRules(BaseModel):
    burst_window_minutes: int = Field(ge=0)
    burst_likes: int = Field(ge=0)


class FlowerRules(BaseModel):
    upload: UploadRules
    streak: StreakRules
    invite: InviteRules
    like: LikeRules
    share: ShareRules
    checkin: CheckinRules
    risk: RiskRules


DEFAULT_RULES = FlowerRules(
    upload=UploadRules(amount=10, daily_limit=3),
    streak=StreakRules(
        day_bonus={"2": 3, "3": 5, "4": 5, "5": 5, "6": 8, "7": 8}, cycle_days=7, cycle_bonus=20
    ),
    invite=InviteRules(inviter=10, invitee_first=0, daily_limit=3),
    like=LikeRules(owner=1, liker_every=2, liker_amount=1, liker_daily_cap=5, work_cap=100),
    share=ShareRules(amount=1),
    checkin=CheckinRules(amount=2),
    risk=RiskRules(burst_window_minutes=10, burst_likes=50),
)


def streak_target(pos: int, s: StreakRules) -> int:
    """Total streak reward for the day at streak position `pos` (1-based)."""
    c = (pos - 1) % s.cycle_days + 1
    return s.day_bonus.get(str(c), 0) + (s.cycle_bonus if c == s.cycle_days else 0)


def current_rules(db: Session) -> tuple[int, FlowerRules]:
    row = db.scalars(select(FlowerRuleVersion).order_by(FlowerRuleVersion.id.desc()).limit(1)).first()
    if row is None:
        raise RuntimeError("no flower rule version; run the seed or migrations")
    return row.id, FlowerRules.model_validate(row.rules)


def save_rules(db: Session, rules: FlowerRules, note: str, admin_id: int | None) -> FlowerRuleVersion:
    """Append a new version (caller commits)."""
    row = FlowerRuleVersion(rules=rules.model_dump(), note=note, created_by=admin_id)
    db.add(row)
    db.flush()
    return row
