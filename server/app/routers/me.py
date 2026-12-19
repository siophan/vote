import logging
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from fastapi.responses import Response
from PIL import Image, ImageOps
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
from app.services.ledger import lock_user
from app.services.payments import close_expired
from app.services.presenters import aware, event_out, order_out, submission_out, user_out
from app.services.users import delete_account, update_profile

log = logging.getLogger(__name__)

# Each close is a WeChat query (+ close) made while the page waits; the jobs timer does the rest.
LAZY_CLOSE_MAX = 1
router = APIRouter(prefix="/me", tags=["me"])

MAX_AVATAR_BYTES = 2 * 1024 * 1024
MAX_AVATAR_PIXELS = 24_000_000  # checked before decoding, like the admin uploads
AVATAR_SIZE = 512  # longest side, px


@router.get("", response_model=UserOut)
def get_me(user: CurrentUser, db: DB) -> UserOut:
    return user_out(db, user)


@router.delete("")
def delete_me(user: CurrentUser, db: DB) -> dict:
    uid = user.id
    delete_account(db, uid)
    # Only once the deletion has committed. The dash separates user 1 from 12.
    _remove_user_files("avatars", uid)
    _remove_user_files("submissions", uid)
    return {"ok": True}


def _remove_user_files(scope: str, user_id: int) -> None:
    folder = UPLOADS_DIR / scope
    try:
        files = list(folder.glob(f"{user_id}-*"))
    except OSError:
        return
    for path in files:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            log.warning("could not remove %s file %s", scope, path.name)


@router.patch("", response_model=UserOut)
def patch_me(data: MePatch, user: CurrentUser, db: DB) -> UserOut:
    update_profile(db, user, data.model_dump(exclude_unset=True))
    return user_out(db, user)


def _encode_avatar(raw: bytes) -> bytes:
    """Re-encode an uploaded picture as a small JPEG: EXIF orientation
    applied, then all metadata (GPS included) dropped, transparency on white."""
    try:
        with Image.open(BytesIO(raw), formats=("JPEG", "PNG", "WEBP", "GIF")) as image:
            if image.width * image.height > MAX_AVATAR_PIXELS:
                raise bad_request("头像图片像素太大，请换一张")
            image.thumbnail((AVATAR_SIZE, AVATAR_SIZE))  # first frame for a GIF
            rgba = ImageOps.exif_transpose(image).convert("RGBA")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise bad_request("请上传 JPG / PNG / WEBP / GIF 图片") from None
    flat = Image.new("RGB", rgba.size, (255, 255, 255))
    flat.paste(rgba, mask=rgba.getchannel("A"))
    out = BytesIO()
    flat.save(out, format="JPEG", quality=85, optimize=True)
    return out.getvalue()


def _write_atomic(target: Path, content: bytes) -> None:
    with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        temp_path = Path(tmp.name)
    try:
        temp_path.write_bytes(content)
        temp_path.chmod(0o644)
        temp_path.replace(target)
    finally:
        temp_path.unlink(missing_ok=True)


@router.post("/avatar", response_model=AvatarOut)
def upload_avatar(file: UploadFile, user: CurrentUser, db: DB) -> AvatarOut:
    content = file.file.read(MAX_AVATAR_BYTES + 1)
    if len(content) > MAX_AVATAR_BYTES:
        raise bad_request("头像图片不能超过 2MB")
    if not content:
        raise bad_request("请上传 JPG / PNG / WEBP / GIF 图片")
    jpeg = _encode_avatar(content)
    # Files are named `{user id}-{content hash}.jpg`; each user keeps only the
    # new avatar and the one it replaces (a page opened earlier may still save
    # that URL), so disk use per user is bounded. The lock serialises this
    # user's uploads so one cannot delete the file another is about to save.
    user = lock_user(db, user.id)
    if user.deleted_at is not None:  # DELETE /me committed while this upload was decoding
        db.rollback()
        raise HTTPException(status_code=401, detail="请先登录")
    folder = UPLOADS_DIR / "avatars"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{user.id}-{sha256(jpeg).hexdigest()[:32]}.jpg"
    target = folder / name
    if not target.exists():
        _write_atomic(target, jpeg)
    keep = {name, (user.avatar_url or "").rsplit("/", 1)[-1]}
    for old in folder.glob(f"{user.id}-*"):
        if old.name not in keep:
            old.unlink(missing_ok=True)
    url = upload_url(f"avatars/{name}")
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
    return [submission_out(s, private=True) for s in subs]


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
    return CheckinOut(bonus=bonus, flower_balance=user.flower_balance, recorded=not user.frozen)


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


# Generated mini program codes, one per invite code. The image depends on the code
# alone, so it never goes stale; caching it keeps a public, unauthenticated URL
# from spending the WeChat getwxacodeunlimit quota on every hit.
INVITE_QR_DIR = UPLOADS_DIR / "invite-qr"
INVITE_QR_TYPES = {".png": "image/png", ".jpg": "image/jpeg"}


def _cached_invite_qr(code: str) -> tuple[bytes, str] | None:
    for suffix, media_type in INVITE_QR_TYPES.items():
        path = INVITE_QR_DIR / (code + suffix)
        if path.is_file():
            return path.read_bytes(), media_type
    return None


def _store_invite_qr(code: str, data: bytes, media_type: str) -> None:
    suffix = ".jpg" if media_type == "image/jpeg" else ".png"
    try:
        INVITE_QR_DIR.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=INVITE_QR_DIR, prefix=".tmp-", delete=False) as tmp:
            tmp.write(data)
        Path(tmp.name).replace(INVITE_QR_DIR / (code + suffix))
    except OSError:
        log.exception("could not cache the invite mini program code %s", code)


@router.get("/invite-qr.png")
def invite_qr_png(db: DB, env: Literal["release", "trial"] = "release", code: str = Query(pattern=r"^[A-Za-z0-9_-]{1,24}$")) -> Response:
    if not _invite_ready():
        raise HTTPException(503, "小程序码暂未开通，请使用好友转发")
    if not db.scalar(select(User.id).where(User.invite_code == code, ~User.frozen, User.deleted_at.is_(None))):
        raise HTTPException(404, "邀请码不可用")
    key = code if env == "release" else "trial." + code
    cached = _cached_invite_qr(key)
    if cached is not None:
        data, media_type = cached
    else:
        try:
            data, media_type = mini_api().invite_image(code) if env == "release" else mini_api().scene_image("i=" + code, env)
        except (httpx.HTTPError, MiniApiError, ValueError, AttributeError):
            raise HTTPException(502, "暂时无法生成小程序码，请使用好友转发") from None
        _store_invite_qr(key, data, media_type)
    return Response(content=data, media_type=media_type, headers={"Cache-Control": "private, max-age=3600"})


@router.get("/invite-poster")
def my_invite_poster(user: CurrentUser, db: DB, env: Literal["trial", "release"] = "release") -> dict:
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

    from app.services.promotion import share_source
    source = share_source(db, user)
    if source and _invite_ready():
        qr_url = f"{base}/api/v1/opc/qr/{source}?env={env}"
    elif env == "trial" and qr_url:
        qr_url += "&env=trial"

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
        "share_source": source,
        "invited_count": int(total),
        "rewarded_count": int(rewarded),
        "pending_count": int(pending),
        "qr_url": qr_url,
        "styles": styles,
    }
