"""Free likes: one per user and work, rewarding the author, the sharer whose
link brought the liker, and the liker every `liker_every` likes a day.

Follows spec §5 「点赞」. Lock order matches the approve path: the submission
row first, then every user involved in one `lock_users` call (ascending id).
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Select, func, select, update
from sqlalchemy.orm import Session

from app.errors import bad_request, not_found
from app.models import Event, Like, Submission, User
from app.rules import china_day
from app.services.common import insert_ignore
from app.services.flower_rules import current_rules
from app.services.flowers import award
from app.services.ledger import lock_users
from app.services.presenters import aware
from app.services.submissions import SUBMISSION_NOT_FOUND, lock_submission

LIKE_OWN_WORK = "不能给自己的作品点赞"
LIKE_NOT_APPROVED = "作品审核通过后才能点赞"
LIKE_AUTHOR_FROZEN = "该作品暂不能点赞"
LIKE_VOTING_CLOSED = "本赛事已结束点赞"
LIKE_LIKER_FROZEN = "账号已被冻结，暂不能点赞"


@dataclass
class LikeResult:
    already_liked: bool
    like_count: int
    liker_bonus: int
    flower_balance: int


def _check_likeable(user: User, sub: Submission, now: datetime) -> None:
    if user.frozen:
        raise bad_request(LIKE_LIKER_FROZEN)
    if sub.user_id == user.id:
        raise bad_request(LIKE_OWN_WORK)
    if sub.status != "approved":
        raise bad_request(LIKE_NOT_APPROVED)
    if sub.author.frozen:
        raise bad_request(LIKE_AUTHOR_FROZEN)
    ends = sub.event.voting_ends_at
    if ends is not None and aware(ends) <= now:
        raise bad_request(LIKE_VOTING_CLOSED)


def _sharer_id(db: Session, from_user_id: int | None, liker_id: int, author_id: int) -> int | None:
    """The sharer must exist, not be frozen, and be neither liker nor author."""
    if from_user_id is None or from_user_id in (liker_id, author_id):
        return None
    sharer = db.get(User, from_user_id)
    if sharer is None or sharer.frozen:
        return None
    return sharer.id


def like_submission(db: Session, user: User, submission_id: int, from_user_id: int | None) -> LikeResult:
    """Record a like and pay its rewards; commits. A repeat like returns
    `already_liked=True` and pays nothing."""
    now = datetime.now(UTC)
    sub = db.get(Submission, submission_id)
    if sub is None:
        raise not_found(SUBMISSION_NOT_FOUND)
    # 1. validate
    _check_likeable(user, sub, now)
    # 3. (resolved before the insert, since it is stored on the like row;
    # a plain read, so the order has no observable effect)
    sharer_id = _sharer_id(db, from_user_id, user.id, sub.user_id)
    day = china_day()
    # 2. insert-ignore: (user_id, submission_id) is unique
    like_id = db.execute(
        insert_ignore(db, Like)
        .values(
            user_id=user.id, submission_id=sub.id, author_id=sub.user_id, event_id=sub.event_id,
            sharer_id=sharer_id, day=day, status="valid", generation=1, created_at=now,
        )
        .on_conflict_do_nothing(index_elements=["user_id", "submission_id"])
        .returning(Like.id)
    ).scalar_one_or_none()
    if like_id is None:
        return LikeResult(already_liked=True, like_count=sub.like_count, liker_bonus=0,
                          flower_balance=user.flower_balance)

    # 4. lock the work and count the like. Re-check under the lock: the work
    # may have been rejected since the unlocked read above.
    sub = lock_submission(db, sub.id)
    if sub.status != "approved":
        raise bad_request(LIKE_NOT_APPROVED)
    sub.like_count += 1
    sub.last_like_at = now
    db.execute(
        update(Event).where(Event.id == sub.event_id)
        .values(like_count=Event.like_count + 1)
        .execution_options(synchronize_session=False)
    )
    users = lock_users(db, *{sub.user_id, user.id, *([sharer_id] if sharer_id else [])})
    author, liker = users[sub.user_id], users[user.id]
    if author.frozen:
        raise bad_request(LIKE_AUTHOR_FROZEN)
    if liker.frozen:
        raise bad_request(LIKE_LIKER_FROZEN)

    version_id, rules = current_rules(db)
    # 5. author first, then the sharer from what is left under work_cap
    owner_amount = min(rules.like.owner, rules.like.work_cap - sub.interaction_flowers)
    paid = award(
        db, author, owner_amount, "like_received",
        idem_key=f"like_owner:{like_id}:1", ref_type="like", ref_id=like_id, rule_version_id=version_id,
    )
    if paid is not None:
        sub.interaction_flowers += paid.delta
    if sharer_id is not None:
        share_amount = min(rules.share.amount, rules.like.work_cap - sub.interaction_flowers)
        paid = award(
            db, users[sharer_id], share_amount, "share_reward",
            idem_key=f"like_share:{like_id}:1", ref_type="like", ref_id=like_id, rule_version_id=version_id,
        )
        if paid is not None:
            sub.interaction_flowers += paid.delta

    # 6. liker: one step every `liker_every` valid likes today, up to the daily cap
    liker_bonus = 0
    n = db.scalar(
        select(func.count()).select_from(Like).where(
            Like.user_id == liker.id, Like.day == day, Like.status == "valid"
        )
    ) or 0
    every = rules.like.liker_every
    step = n // every
    if n % every == 0 and step * rules.like.liker_amount <= rules.like.liker_daily_cap:
        paid = award(
            db, liker, rules.like.liker_amount, "like_given",
            idem_key=f"liker:{liker.id}:{day}:{step}", ref_type="like", ref_id=like_id,
            rule_version_id=version_id,
        )
        if paid is not None:
            liker_bonus = paid.delta

    # 7. burst detection: flag only, never blocks or delays rewards
    risk = rules.risk
    if risk.burst_likes > 0 and not sub.risk_flag:
        recent = db.scalar(
            select(func.count()).select_from(Like).where(
                Like.submission_id == sub.id,
                Like.status == "valid",
                Like.created_at >= now - timedelta(minutes=risk.burst_window_minutes),
            )
        ) or 0
        if recent >= risk.burst_likes:
            sub.risk_flag = True

    result = LikeResult(already_liked=False, like_count=sub.like_count, liker_bonus=liker_bonus,
                        flower_balance=liker.flower_balance)
    db.commit()
    return result


def liked_ids(db: Session, user: User | None, submission_ids: list[int]) -> set[int]:
    """Which of these works the user has a like record on (valid or voided:
    a voided like cannot be repeated, so the button stays in its liked state)."""
    if user is None or not submission_ids:
        return set()
    return set(db.scalars(
        select(Like.submission_id).where(Like.user_id == user.id, Like.submission_id.in_(submission_ids))
    ))


def rankable(stmt: Select) -> Select:
    """Restrict a Submission query to works that may appear in rankings:
    approved, and the author is not frozen."""
    # correlate(None): stand-alone subquery even when the caller joins users
    frozen = select(User.id).where(User.frozen.is_(True)).correlate(None)
    return stmt.where(Submission.status == "approved", Submission.user_id.not_in(frozen))
