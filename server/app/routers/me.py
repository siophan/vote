import logging
import uuid
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select

from app.config import UPLOADS_DIR, get_settings
from app.deps import DB, CurrentUser
from app.errors import bad_request
from app.models import Enrollment, Event, Invitation, Order, Submission, User
from app.routers.common import Pagination
from app.rules import asset_url, upload_url
from app.routers.content import public_content
from app.wechat import MiniApiError, mini_api
from app.schemas import (
    AvatarOut,
    CheckinOut,
    EventOut,
    FlowerSummaryOut,
    InvitationOut,
    InviteeOut,
    MePatch,
    OrderOut,
    Page,
    SubmissionOut,
    UserOut,
)
from app.services.checkins import checkin
from app.services.flower_summary import flower_summary
from app.services.payments import close_expired
from app.services.presenters import aware, event_out, order_out, submission_out, user_out
from app.services.users import delete_account, update_profile

log = logging.getLogger(__name__)

# Each close is a WeChat query (+ close) made while the page waits; the jobs timer does the rest.
LAZY_CLOSE_MAX = 1
router = APIRouter(prefix="/me", tags=["me"])

MAX_AVATAR_BYTES = 2 * 1024 * 1024


@router.get("", response_model=UserOut)
def get_me(user: CurrentUser, db: DB) -> UserOut:
    return user_out(db, user)


@router.delete("")
def delete_me(user: CurrentUser, db: DB) -> dict:
    delete_account(db, user.id)
    return {"ok": True}


@router.patch("", response_model=UserOut)
def patch_me(data: MePatch, user: CurrentUser, db: DB) -> UserOut:
    update_profile(db, user, data.model_dump(exclude_unset=True))
    return user_out(db, user)


def _image_ext(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    return None


@router.post("/avatar", response_model=AvatarOut)
def upload_avatar(file: UploadFile, user: CurrentUser, db: DB) -> AvatarOut:
    content = file.file.read(MAX_AVATAR_BYTES + 1)
    if len(content) > MAX_AVATAR_BYTES:
        raise bad_request("头像图片不能超过 2MB")
    ext = _image_ext(content[:16])
    if not content or ext is None:
        raise bad_request("请上传 JPG / PNG / WEBP / GIF 图片")
    rel = f"avatars/{user.id}-{uuid.uuid4().hex}.{ext}"
    dest = UPLOADS_DIR / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(content)
    url = upload_url(rel)
    user.avatar_url = url
    db.commit()
    return AvatarOut(avatar_url=url)


@router.get("/enrollments", response_model=list[EventOut])
def my_enrollments(user: CurrentUser, db: DB) -> list[EventOut]:
    events = db.scalars(
        select(Event).join(Enrollment, Enrollment.event_id == Event.id)
        .where(Enrollment.user_id == user.id)
        .order_by(Enrollment.created_at.desc(), Enrollment.id.desc())
    ).unique().all()
    return [event_out(e, enrolled=True) for e in events]


@router.get("/submissions", response_model=list[SubmissionOut])
def my_submissions(user: CurrentUser, db: DB) -> list[SubmissionOut]:
    subs = db.scalars(
        select(Submission).where(Submission.user_id == user.id).order_by(Submission.id.desc())
    ).unique().all()
    return [submission_out(s) for s in subs]


@router.get("/orders", response_model=list[OrderOut])
def my_orders(user: CurrentUser, db: DB) -> list[OrderOut]:
    uid = user.id
    try:
        close_expired(  # backstop for the jobs timer, which also reconciles abnormal payments
            db, user_id=uid, max_orders=LAZY_CLOSE_MAX, reconcile_abnormal=False
        )
    except Exception:
        db.rollback()
        log.exception("closing expired orders for user %s failed", uid)
    orders = db.scalars(select(Order).where(Order.user_id == uid).order_by(Order.id.desc())).unique().all()
    from app.services.after_sales import attach_cases
    return attach_cases(db, [order_out(o) for o in orders])


@router.post("/checkin", response_model=CheckinOut)
def daily_checkin(user: CurrentUser, db: DB) -> CheckinOut:
    bonus = checkin(db, user)
    return CheckinOut(bonus=bonus, flower_balance=user.flower_balance)


@router.get("/flowers/summary", response_model=FlowerSummaryOut)
def my_flower_summary(user: CurrentUser, db: DB) -> FlowerSummaryOut:
    return flower_summary(db, user)


@router.get("/invitations", response_model=Page[InvitationOut])
def my_invitations(user: CurrentUser, db: DB, pg: Annotated[Pagination, Depends()]) -> Page[InvitationOut]:
    total = db.scalar(select(func.count()).select_from(Invitation).where(Invitation.inviter_id == user.id)) or 0
    rows = db.execute(
        select(Invitation, User).join(User, User.id == Invitation.invitee_id)
        .where(Invitation.inviter_id == user.id)
        .order_by(Invitation.created_at.desc(), Invitation.invitee_id.desc())
        .offset(pg.offset).limit(pg.page_size)
    ).all()
    items = [
        InvitationOut(
            invitee=InviteeOut(id=u.id, nickname=u.nickname, avatar_url=u.avatar_url),
            status=inv.status,
            created_at=aware(inv.created_at),
            rewarded_at=aware(inv.rewarded_at) if inv.rewarded_at else None,
        )
        for inv, u in rows
    ]
    return Page(items=items, total=total)


def _invite_ready() -> bool:
    settings = get_settings()
    return bool(settings.WECHAT_APPID and settings.WECHAT_SECRET and not settings.WECHAT_MOCK_LOGIN)


@router.get("/invite-qr.png")
def invite_qr_png(db: DB, code: str = Query(pattern=r"^[A-Za-z0-9_-]{1,24}$")) -> Response:
    if not _invite_ready():
        raise HTTPException(503, "小程序码暂未开通，请使用好友转发")
    if not db.scalar(select(User.id).where(User.invite_code == code, ~User.frozen, User.deleted_at.is_(None))):
        raise HTTPException(404, "邀请码不可用")
    try:
        data, media_type = mini_api().invite_image(code)
    except (httpx.HTTPError, MiniApiError, ValueError, AttributeError):
        raise HTTPException(502, "暂时无法生成小程序码，请使用好友转发") from None
    return Response(content=data, media_type=media_type, headers={"Cache-Control": "private, max-age=3600"})


@router.get("/invite-poster")
def my_invite_poster(user: CurrentUser, db: DB) -> dict:
    """邀请参赛海报生成页 V1 数据（专属邀请码、统计与 3 种风格模板）."""
    from app.services.opc import ensure_user_invite_code

    code = ensure_user_invite_code(db, user)
    db.commit()
    total = db.scalar(select(func.count()).select_from(Invitation).where(Invitation.inviter_id == user.id)) or 0
    rewarded = db.scalar(
        select(func.count()).select_from(Invitation).where(
            Invitation.inviter_id == user.id, Invitation.status == "rewarded"
        )
    ) or 0
    pending = db.scalar(
        select(func.count()).select_from(Invitation).where(
            Invitation.inviter_id == user.id, Invitation.status == "pending"
        )
    ) or 0

    base = get_settings().ASSET_BASE_URL.split("/static/")[0].rstrip("/")
    qr_url = f"{base}/api/v1/me/invite-qr.png?code={code}" if _invite_ready() else ""

    palette = [
        ("warm", "#E8632C", "#C44E1E", "#FFF0E8", "v9-event-family-photo.jpg"),
        ("happy", "#D98B3A", "#A8661F", "#FFF3E4", "v9-event-joyful-baby.jpg"),
        ("gather", "#2F9E74", "#227A59", "#E9F6F0", "v9-event-talent-show.jpg"),
    ]
    styles = []
    items = public_content("posters", db)["content"]["items"]
    for item, (key, color, dark, light, fallback) in zip(items, palette):
        custom = asset_url(item.get("cover"))
        styles.append(dict(item, key=key, color=color, color_dark=dark, color_light=light,
                           custom_cover=custom, image_url=custom or asset_url(fallback)))
    return {
        "user_id": user.id,
        "nickname": user.nickname,
        "avatar_url": user.avatar_url,
        "invite_code": code,
        "invited_count": int(total),
        "rewarded_count": int(rewarded),
        "pending_count": int(pending),
        "qr_url": qr_url,
        "styles": styles,
    }
