from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import bad_request, not_found
from app.models import Submission, User
from app.rules import (
    DUPLICATE_VIDEO_OTHER,
    DUPLICATE_VIDEO_OWN,
    VIDEO_LINK_ERROR,
    china_day,
    normalize_video_url,
)
from app.schemas import FeedPatch, ReviewIn, SubmissionIn
from app.services.seasons import entry_groups
from app.services.work_control import decision, record, withdraw_prize
from app.services.events import enroll, get_event_or_404
from app.services.review_rewards import on_approved, on_unapproved

SUBMISSION_NOT_FOUND = "作品不存在"
FEED_INFO_REQUIRED = "请填写视频 token"
FEED_FIELDS = ("finder_user_name", "feed_id", "feed_token", "cover_url")


def ensure_video_unused(db: Session, video_url: str | None, user_id: int, exclude_id: int | None = None) -> None:
    """A video may back only one live (pending/approved) submission, across all
    users: resubmitting it would earn the upload reward again, and someone else's
    video is not yours to enter. A rejected submission frees the link."""
    if not video_url:
        return
    stmt = select(Submission.user_id).where(Submission.video_url == video_url, Submission.status != "rejected")
    if exclude_id is not None:
        stmt = stmt.where(Submission.id != exclude_id)
    owner = db.scalars(stmt.limit(1)).first()
    if owner is not None:
        raise bad_request(DUPLICATE_VIDEO_OWN if owner == user_id else DUPLICATE_VIDEO_OTHER)


def ensure_feed_unused(db: Session, sub: Submission) -> None:
    """Short links for one video can differ between copies, so the link check
    can miss a repeat. The feed_id / feed_token that operators fill in while
    reviewing identify the video itself; refuse a second live submission of it."""
    clauses = []
    if sub.finder_user_name and sub.feed_id:
        clauses.append((Submission.finder_user_name == sub.finder_user_name) & (Submission.feed_id == sub.feed_id))
    if sub.feed_token:
        clauses.append(Submission.feed_token == sub.feed_token)
    if not clauses:
        return
    other = db.scalars(
        select(Submission.id).where(
            Submission.id != sub.id, Submission.status != "rejected", or_(*clauses)
        ).limit(1)
    ).first()
    if other is not None:
        raise bad_request(f"这条视频与作品 #{other} 是同一条视频，请驳回本条投稿")


def ensure_feed_info(sub: Submission) -> None:
    """An approved work needs a feed_token so the work page can play it
    (<channel-video>); it also identifies the video, catching repeats whose short
    links differ. finder_user_name + feed_id are optional: when present the work
    page also offers a jump to 视频号 (wx.openChannelsActivity)."""
    if not sub.feed_token:
        raise bad_request(FEED_INFO_REQUIRED)


FEED_TOKEN_PREFIX = "token/"


def normalize_feed_token(value: str) -> str | None:
    """<channel-video feed-token> only accepts the token with its "token/" prefix
    (without it the player fails with 1416106), but operators often paste just
    the bare part. Store it in the form the player needs."""
    value = value.strip()
    if not value:
        return None
    return value if value.startswith(FEED_TOKEN_PREFIX) else FEED_TOKEN_PREFIX + value


def _apply_feed_fields(sub: Submission, values: dict) -> None:
    for field in FEED_FIELDS:
        value = values.get(field)
        if value is None:
            continue
        setattr(sub, field, normalize_feed_token(value) if field == "feed_token" else value.strip() or None)


def create_submission(db: Session, user: User, data: SubmissionIn) -> Submission:
    if user.frozen:
        raise bad_request("账号已被冻结，暂不能投稿")
    event = get_event_or_404(db, data.event_id)
    title = data.title.strip()
    if not title:
        raise bad_request("请填写作品标题")
    submit_mode = data.submit_mode or "link"
    finder_nickname = (data.finder_nickname or "").strip() or None
    video_url: str | None = None
    if submit_mode == "platform_find":
        if not finder_nickname:
            raise bad_request("请填写您的视频号昵称，方便平台帮您找到作品")
        if data.video_url and data.video_url.strip():
            video_url = normalize_video_url(data.video_url)
            if video_url is None:
                raise bad_request(VIDEO_LINK_ERROR)
            ensure_video_unused(db, video_url, user.id)
    else:
        if not data.video_url:
            raise bad_request(VIDEO_LINK_ERROR)
        video_url = normalize_video_url(data.video_url)
        if video_url is None:
            raise bad_request(VIDEO_LINK_ERROR)
        ensure_video_unused(db, video_url, user.id)
    group = data.entry_group or entry_groups(event)[0]
    if group not in entry_groups(event):
        raise bad_request("请选择该赛事的参赛组别")
    enroll(db, user, event)
    sub = Submission(
        user_id=user.id,
        event_id=event.id,
        title=title,
        description=(data.description or "").strip(),
        submit_mode=submit_mode,
        finder_nickname=finder_nickname,
        video_url=video_url,
        entry_group=group,
        status="pending",
        upload_day=china_day(),
    )
    db.add(sub)
    try:
        db.commit()
    except IntegrityError:  # lost a race on uq_submissions_live_video
        db.rollback()
        raise bad_request(DUPLICATE_VIDEO_OWN) from None
    db.refresh(sub)
    return sub


def lock_submission(db: Session, submission_id: int) -> Submission:
    sub = db.scalars(
        select(Submission)
        .where(Submission.id == submission_id)
        # FOR NO KEY UPDATE: compatible with the FOR KEY SHARE a like insert
        # takes on this row (see ledger.lock_user).
        .with_for_update(of=Submission, key_share=True)
        .execution_options(populate_existing=True)
    ).unique().one_or_none()
    if sub is None:
        raise not_found(SUBMISSION_NOT_FOUND)
    return sub


def review_submission(db: Session, submission_id: int, data: ReviewIn, actor) -> Submission:
    sub = lock_submission(db, submission_id)
    control = decision(db, sub, data.revision)
    if control.recycled:
        raise bad_request("请先从回收站恢复作品")
    if data.revision is not None and data.action == "reject" and not (data.reason or "").strip():
        raise bad_request("请填写驳回原因")
    if data.video_url is not None and data.video_url.strip():
        norm = normalize_video_url(data.video_url)
        if norm is None:
            raise bad_request(VIDEO_LINK_ERROR)
        ensure_video_unused(db, norm, sub.user_id, exclude_id=sub.id)
        sub.video_url = norm
    _apply_feed_fields(sub, data.model_dump(include=set(FEED_FIELDS)))
    sub.reviewed_at = datetime.now(UTC)
    was_approved = sub.status == "approved"
    note = ""
    if data.action == "approve":
        if sub.status == "rejected":  # re-approving would re-occupy the link
            ensure_video_unused(db, sub.video_url, sub.user_id, exclude_id=sub.id)
        ensure_feed_info(sub)
        ensure_feed_unused(db, sub)
        sub.status = "approved"
        sub.reject_reason = None
        if not was_approved:  # approving it again only updates the fields above
            on_approved(db, sub)
        from app.services.opc import touch_attribution
        touch_attribution(db, sub.user_id)
    else:
        sub.status = "rejected"
        sub.reject_reason = (data.reason or "").strip() or "未通过审核"
        if was_approved:
            on_unapproved(db, sub)
            control.homepage = control.popular = False
            note = withdraw_prize(db, sub.id)
        note = sub.reject_reason + note
    record(control, actor, "审核通过" if data.action == "approve" else ("撤回审核" if was_approved else "驳回"), note)
    db.commit()
    db.refresh(sub)
    return sub


def update_feed_info(db: Session, submission_id: int, data: FeedPatch, actor) -> Submission:
    """Fix the 视频号 info of a submission without changing its status."""
    sub = lock_submission(db, submission_id)
    if data.video_url is not None and data.video_url.strip():
        norm = normalize_video_url(data.video_url)
        if norm is None:
            raise bad_request(VIDEO_LINK_ERROR)
        ensure_video_unused(db, norm, sub.user_id, exclude_id=sub.id)
        sub.video_url = norm
    control = decision(db, sub, data.revision)
    if control.recycled:
        raise bad_request("请先从回收站恢复作品")
    if data.title is not None:
        if not data.title.strip():
            raise bad_request("标题不能为空")
        sub.title = data.title.strip()
    if data.description is not None:
        sub.description = data.description.strip()
    if data.entry_group is not None and data.entry_group != sub.entry_group:
        if data.entry_group not in entry_groups(sub.event):
            raise bad_request("请选择本赛事的参赛组别")
        sub.entry_group = data.entry_group
    record(control, actor, "编辑作品")
    _apply_feed_fields(sub, data.model_dump(exclude_unset=True))
    if sub.status == "approved":
        ensure_feed_info(sub)
    if sub.status != "rejected":
        ensure_feed_unused(db, sub)
    db.commit()
    db.refresh(sub)
    return sub
