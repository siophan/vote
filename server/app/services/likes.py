"""Free likes: one per user and work, rewarding the author, the sharer whose
link brought the liker, and the liker every `liker_every` likes a day.

Follows spec §5 「点赞」. Lock order matches the approve path: the submission
row first, then every user involved in one `lock_users` call (ascending id).
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Select, case, func, select, update
from sqlalchemy.orm import Session

from app.errors import bad_request, not_found
from app.models import WorkControl, Event, Like, SeasonEntry, Submission, User
from app.rules import china_day
from app.zones import open_all_year
from app.services.common import insert_ignore
from app.services.events import lock_event
from app.services.flower_rules import FlowerRules, current_rules
from app.services.flowers import award, claw_back, find_award
from app.services.invitations import deleted_openid_prefix
from app.services.ledger import lock_users
from app.services.seasons import season_status, voting_cutoff
from app.services.work_control import blocked_ids, public_filter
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


def voting_state(db: Session, sub: Submission, now: datetime) -> tuple[bool, str | None]:
    """Return event visibility and the reason voting is unavailable, if any."""
    if not open_all_year(db, sub.event):
        season = sub.event.season
        if not db.get(SeasonEntry, sub.event_id) or not season or season.publication not in ("published", "archived"):
            return False, LIKE_VOTING_CLOSED
        if season.publication == "archived":
            return True, LIKE_VOTING_CLOSED
        if season_status(season) == "即将开始":
            return True, "赛期尚未开始"
    if sub.author.frozen:
        return True, LIKE_AUTHOR_FROZEN
    ends = voting_cutoff(sub.event)
    if ends is not None and ends <= now:
        return True, LIKE_VOTING_CLOSED
    return True, None


def _check_likeable(user: User, sub: Submission) -> None:
    if user.frozen:
        raise bad_request(LIKE_LIKER_FROZEN)
    if sub.user_id == user.id:
        raise bad_request(LIKE_OWN_WORK)
    if sub.status != "approved":
        raise bad_request(LIKE_NOT_APPROVED)


def _prior_accounts(user: User):
    return select(User.id).where(User.deleted_at.is_not(None),
                                 User.openid.like(deleted_openid_prefix(user.openid) + "%"))


def _liked_before_deletion(db: Session, user: User, submission_id: int) -> bool:
    """Whether an earlier, deleted account of the same WeChat account has a
    like on the work (valid or voided): one like per person, not per account.
    Needs no lock: deleted accounts cannot like, and like rows are never
    removed, so the answer cannot change under us."""
    return db.scalar(
        select(Like.id).where(Like.submission_id == submission_id, Like.user_id.in_(_prior_accounts(user))).limit(1)
    ) is not None


def _sharer_id(db: Session, from_user_id: int | None, liker_id: int, author_id: int) -> int | None:
    """The sharer must exist, not be frozen, and be neither liker nor author."""
    if from_user_id is None or from_user_id in (liker_id, author_id):
        return None
    sharer = db.get(User, from_user_id)
    if sharer is None or sharer.frozen:
        return None
    return sharer.id


def owner_key(like_id: int, generation: int) -> str:
    return f"like_owner:{like_id}:{generation}"


def share_key(like_id: int, generation: int) -> str:
    return f"like_share:{like_id}:{generation}"


def _pay_owner_and_share(
    db: Session, sub: Submission, like_id: int, generation: int,
    author: User, sharer: User | None, version_id: int, rules: FlowerRules,
) -> None:
    """Spec §5 step 5: the author's reward first, then the sharer's from
    what is left under `work_cap`. Counts what was actually paid towards
    `interaction_flowers`. Caller holds the submission and user locks."""
    owner_amount = min(rules.like.owner, rules.like.work_cap - sub.interaction_flowers)
    paid = award(
        db, author, owner_amount, "like_received",
        idem_key=owner_key(like_id, generation), ref_type="like", ref_id=like_id, rule_version_id=version_id,
    )
    if paid is not None:
        sub.interaction_flowers += paid.delta
    if sharer is not None:
        share_amount = min(rules.share.amount, rules.like.work_cap - sub.interaction_flowers)
        paid = award(
            db, sharer, share_amount, "share_reward",
            idem_key=share_key(like_id, generation), ref_type="like", ref_id=like_id, rule_version_id=version_id,
        )
        if paid is not None:
            sub.interaction_flowers += paid.delta


def like_submission(db: Session, user: User, submission_id: int, from_user_id: int | None) -> LikeResult:
    """Record a like and pay its rewards; commits. A repeat like returns
    `already_liked=True` and pays nothing."""
    now = datetime.now(UTC)
    sub = db.get(Submission, submission_id)
    if sub is None:
        raise not_found(SUBMISSION_NOT_FOUND)
    # 1. validate
    _, reason = voting_state(db, sub, now)
    if reason:
        raise bad_request(reason)
    if db.scalar(blocked_ids().where(WorkControl.work_id == sub.id)):
        raise bad_request(LIKE_NOT_APPROVED)
    _check_likeable(user, sub)
    if _liked_before_deletion(db, user, sub.id):
        return LikeResult(already_liked=True, like_count=sub.like_count, liker_bonus=0,
                          flower_balance=user.flower_balance)
    # Lock the work, its event, then all users before inserting the FK row.
    # Delete-account changes a unique user key and cannot upgrade its lock
    # while a concurrent insert holds KEY SHARE on the very same user.
    sub = lock_submission(db, sub.id)
    if sub.status != "approved" or db.scalar(blocked_ids().where(WorkControl.work_id == sub.id)):
        raise bad_request(LIKE_NOT_APPROVED)
    lock_event(db, sub.event_id)
    sharer_id = _sharer_id(db, from_user_id, user.id, sub.user_id)
    users = lock_users(db, *{sub.user_id, user.id, *([sharer_id] if sharer_id else [])})
    author, liker = users[sub.user_id], users[user.id]
    if author.frozen or author.deleted_at:
        raise bad_request(LIKE_AUTHOR_FROZEN)
    if liker.frozen or liker.deleted_at:
        raise bad_request(LIKE_LIKER_FROZEN)
    if sharer_id is not None and users[sharer_id].frozen:
        sharer_id = None
    now = datetime.now(UTC)
    _, reason = voting_state(db, sub, now)
    if reason:
        raise bad_request(reason)
    day = china_day(now)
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

    sub.like_count += 1
    sub.last_like_at = now
    db.execute(
        update(Event).where(Event.id == sub.event_id)
        .values(like_count=Event.like_count + 1)
        .execution_options(synchronize_session=False)
    )
    version_id, rules = current_rules(db)
    # 5. author first, then the sharer from what is left under work_cap
    _pay_owner_and_share(db, sub, like_id, 1, author, users.get(sharer_id), version_id, rules)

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
        select(Like.submission_id).where(Like.submission_id.in_(submission_ids),
                                         (Like.user_id == user.id) | Like.user_id.in_(_prior_accounts(user)))
    ))


def rankable(stmt: Select) -> Select:
    return stmt.where(*public_filter())


# ---------- operator review: void and restore likes ----------

MAX_LIKE_BATCH = 1000
LIKE_TARGET_REQUIRED = "请指定要作废的点赞或用户"
LIKE_BATCH_TOO_LARGE = "单次最多处理 1000 条"


def _lock_batch(db: Session, likes: list[Like]) -> tuple[dict[int, Submission], set[int]]:
    """First step of a batch: lock every submission the likes touch, in
    ascending id order, and re-read the likes. Every writer of a like's
    status holds its submission lock, so the statuses seen now hold until
    commit. Returns the locked submissions and the authors and sharers to
    lock next.

    Batch lock order is submissions -> events -> users, the order the like
    path takes (submission, its event's UPDATE, then `lock_users`), so a
    batch never holds a user or event lock while waiting on a submission."""
    subs = {sid: lock_submission(db, sid) for sid in sorted({lk.submission_id for lk in likes})}
    db.scalars(
        select(Like).where(Like.id.in_([lk.id for lk in likes])).execution_options(populate_existing=True)
    ).all()
    user_ids = {lk.author_id for lk in likes} | {lk.sharer_id for lk in likes if lk.sharer_id is not None}
    return subs, user_ids


def _shift_event_counts(db: Session, likes: list[Like], step: int) -> None:
    """Move each event's like_count by `step` per like, ascending event id.
    Runs between the submission and user locks, where the like path updates
    the event too (submission -> event -> users). A display count set by an
    operator may be lower than the likes it holds; never go below 0."""
    per_event: dict[int, int] = {}
    for lk in likes:
        per_event[lk.event_id] = per_event.get(lk.event_id, 0) + step
    for event_id in sorted(per_event):
        n = per_event[event_id]
        db.execute(
            update(Event).where(Event.id == event_id)
            .values(like_count=case((Event.like_count + n < 0, 0), else_=Event.like_count + n))
            .execution_options(synchronize_session=False)
        )


def invalidate_likes(
    db: Session,
    *,
    like_ids: list[int] | None,
    user_id: int | None,
    since: datetime | None,
    until: datetime | None,
    reason: str,
) -> tuple[int, int]:
    """Void valid likes picked by id and/or liker (optionally within
    [since, until)) and claw back the owner and share rewards of their
    current generation. The liker's own reward stays (spec §5: one step
    covers several likes). Returns (likes voided, ledger rows clawed back).
    Does not commit."""
    if not like_ids and user_id is None:
        raise bad_request(LIKE_TARGET_REQUIRED)
    if like_ids and len(set(like_ids)) > MAX_LIKE_BATCH:
        raise bad_request(LIKE_BATCH_TOO_LARGE)
    stmt = select(Like).where(Like.status == "valid")
    if like_ids:
        stmt = stmt.where(Like.id.in_(set(like_ids)))
    if user_id is not None:
        stmt = stmt.where(Like.user_id == user_id)
    if since is not None:
        stmt = stmt.where(Like.created_at >= aware(since))
    if until is not None:
        stmt = stmt.where(Like.created_at < aware(until))
    likes = db.scalars(stmt.order_by(Like.id).limit(MAX_LIKE_BATCH + 1)).all()
    if len(likes) > MAX_LIKE_BATCH:
        raise bad_request(LIKE_BATCH_TOO_LARGE)
    if not likes:
        return 0, 0

    subs, user_ids = _lock_batch(db, likes)
    likes = [lk for lk in likes if lk.status == "valid"]
    _shift_event_counts(db, likes, -1)
    lock_users(db, *user_ids)

    now = datetime.now(UTC)
    note = f"点赞作废：{reason}"
    clawed = 0
    for lk in likes:
        sub = subs[lk.submission_id]
        lk.status = "invalid"
        lk.invalid_reason = reason
        lk.invalidated_at = now
        sub.like_count -= 1
        for key in (owner_key(lk.id, lk.generation), share_key(lk.id, lk.generation)):
            entry = find_award(db, key)
            if entry is None:
                continue
            amount = claw_back(db, entry, note)
            if amount:
                clawed += 1
                sub.interaction_flowers = max(0, sub.interaction_flowers - amount)
    db.flush()
    return len(likes), clawed


def restore_likes(db: Session, like_ids: list[int], reason: str) -> int:
    """Bring voided likes back (appeal upheld): bump `generation`, count them
    again and re-pay owner and share rewards under the current rules and the
    work's remaining `work_cap`, with new-generation keys. Earlier clawbacks
    and debt stand. Frozen authors or sharers get nothing (no back-pay), and
    a work that is no longer approved pays nothing either, as a like there
    would not. Returns the number restored. Does not commit."""
    if len(set(like_ids)) > MAX_LIKE_BATCH:
        raise bad_request(LIKE_BATCH_TOO_LARGE)
    if not like_ids:
        return 0
    likes = db.scalars(
        select(Like).where(Like.id.in_(set(like_ids)), Like.status == "invalid").order_by(Like.id)
    ).all()
    if not likes:
        return 0

    subs, user_ids = _lock_batch(db, likes)
    likes = [lk for lk in likes if lk.status == "invalid"]
    _shift_event_counts(db, likes, +1)
    users = lock_users(db, *user_ids)

    version_id, rules = current_rules(db)
    for lk in likes:
        sub = subs[lk.submission_id]
        lk.status = "valid"
        lk.generation += 1
        lk.invalid_reason = f"已恢复：{reason}"
        sub.like_count += 1
        if sub.status == "approved":
            _pay_owner_and_share(
                db, sub, lk.id, lk.generation, users[lk.author_id],
                users.get(lk.sharer_id), version_id, rules,
            )
    db.flush()
    return len(likes)


# ---------- a work's review outcome changes: take back and re-pay its likes ----------


def _valid_likes(db: Session, sub: Submission) -> list[Like]:
    return db.scalars(
        select(Like).where(Like.submission_id == sub.id, Like.status == "valid").order_by(Like.id)
    ).all()


def _held(db: Session, key: str) -> bool:
    """Whether the reward booked under `key` was paid and not clawed back."""
    entry = find_award(db, key)
    return entry is not None and find_award(db, f"claw:{entry.id}") is None


def _unpaid_likes(db: Session, sub: Submission) -> list[Like]:
    """Valid likes of the work whose current generation holds no reward, i.e.
    whose rewards were taken back when the work was rejected."""
    return [
        lk for lk in _valid_likes(db, sub)
        if not _held(db, owner_key(lk.id, lk.generation)) and not _held(db, share_key(lk.id, lk.generation))
    ]


def like_payees(db: Session, sub: Submission) -> set[int]:
    """Sharers that `claw_back_work_likes` / `repay_work_likes` may touch
    (the author always is), so the caller can lock them up front."""
    return {lk.sharer_id for lk in _valid_likes(db, sub) if lk.sharer_id is not None}


def claw_back_work_likes(db: Session, sub: Submission, note: str) -> None:
    """An approved work was rejected: take back the owner and share rewards of
    its valid likes (current generation), as `invalidate_likes` does, with
    debt for what the balance does not cover. The likes stay valid and
    counted; the likers' own rewards stay. Without this, the freed link could
    be submitted again and the same people's likes would pay a second round.
    Caller holds the submission lock and the author's and sharers' locks."""
    for lk in _valid_likes(db, sub):
        for key in (owner_key(lk.id, lk.generation), share_key(lk.id, lk.generation)):
            entry = find_award(db, key)
            if entry is None:
                continue
            amount = claw_back(db, entry, note)
            sub.interaction_flowers = max(0, sub.interaction_flowers - amount)


def repay_work_likes(db: Session, sub: Submission) -> None:
    """A rejected work is approved again: pay its likes' owner and share
    rewards anew (new generation, current rules, remaining `work_cap`), as
    `restore_likes` does. Only likes whose rewards were taken back qualify,
    so nothing pays twice; frozen users get nothing (no back-pay). Caller
    holds the submission lock and the author's and sharers' locks."""
    likes = _unpaid_likes(db, sub)
    if not likes:
        return
    version_id, rules = current_rules(db)
    author = db.get(User, sub.user_id)
    for lk in likes:
        lk.generation += 1
        sharer = db.get(User, lk.sharer_id) if lk.sharer_id is not None else None
        _pay_owner_and_share(db, sub, lk.id, lk.generation, author, sharer, version_id, rules)
    db.flush()
