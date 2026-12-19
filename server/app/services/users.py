import logging
import unicodedata
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import case, delete, select, update
from sqlalchemy.orm import Session

from app.errors import bad_request
from app.rules import normalize_city
from app.models import (
    OpcApplication, Order, Promoter, SeasonReservation, ServiceBooking, Submission, User,
    YanggeReservation, YanggeWork,
)
from app.services import after_sales, shipping
from app.services.common import insert_ignore
from app.services.invitations import bind_invitation, deleted_openid_prefix
from app.services.ledger import apply_delta, lock_user, lock_users


log = logging.getLogger(__name__)

# Characters a nickname may never hold: controls, format characters
# (zero-width, bidi overrides, BOM), surrogates, private use, line/paragraph
# separators, and unassigned code points and noncharacters (U+FFFE, U+FFFF:
# not even legal in XML, so one would break the works export).
_FORBIDDEN_CATEGORIES = {"Cc", "Cf", "Cs", "Co", "Zl", "Zp", "Cn"}
# Python's Unicode tables lag behind phones: an emoji newer than them reads as
# unassigned (Cn). The supplementary emoji blocks keep their unassigned points.
_NEW_EMOJI_BLOCK = range(0x1F000, 0x1FB00)
_PLAIN_TEXT_FORBIDDEN = {"Cc", "Cf"}
# Hangul fillers render as blank space; a nickname of only these looks empty.
_BLANK_FILLERS = {"\u3164", "\u115f", "\u1160", "\uffa0"}
ZWJ = "\u200d"
UNSUPPORTED_CHARS = "{}含有不支持的字符"
NICKNAME_RESERVED = "这个昵称不能使用，请换一个"
ACCOUNT_GONE = "请先登录"  # same reply deps.get_current_user gives a deleted account


def _emoji_joiner(text: str, i: int) -> bool:
    """A zero-width joiner inside an emoji sequence (👩‍🌾, ❤️‍🔥): kept, unlike
    a stray one, which only hides text."""
    if i == 0 or i == len(text) - 1:
        return False
    before, after = text[i - 1], text[i + 1]
    return (unicodedata.category(before) in ("So", "Sk") or before == "\ufe0f") and unicodedata.category(after) == "So"


def _forbidden_char(text: str, i: int, categories: set[str]) -> bool:
    ch = text[i]
    category = unicodedata.category(ch)
    if category not in categories:
        return False
    if ch == ZWJ:
        return not _emoji_joiner(text, i)
    if category == "Cn":
        noncharacter = 0xFDD0 <= ord(ch) <= 0xFDEF or ord(ch) & 0xFFFE == 0xFFFE
        return noncharacter or ord(ch) not in _NEW_EMOJI_BLOCK
    return True


def _has_forbidden(text: str, categories: set[str]) -> bool:
    return any(_forbidden_char(text, i, categories) for i in range(len(text)))


def clean_nickname(value: str | None) -> str:
    nickname = (value or "").strip()
    if _has_forbidden(nickname, _FORBIDDEN_CATEGORIES):
        raise bad_request(UNSUPPORTED_CHARS.format("昵称"))
    visible = "".join(ch for ch in nickname if not ch.isspace() and ch not in _BLANK_FILLERS and ch != ZWJ)
    if not visible:
        raise bad_request("昵称不能为空")
    if visible == DELETED_NICKNAME or "官方" in visible or "客服" in visible:
        raise bad_request(NICKNAME_RESERVED)
    return nickname


def update_profile(db: Session, user: User, changes: dict) -> None:
    """Validate, then write under the user lock. A deletion that committed
    since `user` was loaded wins: the write is refused, never put back onto
    the wiped row. Commits."""
    nickname = clean_nickname(changes["nickname"]) if "nickname" in changes else None
    plain = {}
    for field, label in (("district", "区县"), ("community", "社区")):
        if field in changes and changes[field] is not None:
            plain[field] = changes[field].strip()
            if _has_forbidden(plain[field], _PLAIN_TEXT_FORBIDDEN):
                raise bad_request(UNSUPPORTED_CHARS.format(label))
    user = lock_user(db, user.id)
    if user.deleted_at is not None:
        db.rollback()
        raise HTTPException(status_code=401, detail=ACCOUNT_GONE)
    if nickname is not None:
        user.nickname = nickname
    if "avatar_url" in changes:
        # Avatars are set only by POST /me/avatar (re-encoded, on our host).
        # Here the avatar can be cleared or re-sent unchanged, nothing else.
        avatar = (changes["avatar_url"] or "").strip() or None
        if avatar is not None and avatar != user.avatar_url:
            db.rollback()
            raise bad_request("请通过上传更换头像")
        user.avatar_url = avatar
    if changes.get("city") is not None:
        user.city = normalize_city(changes["city"])
    for field, value in plain.items():
        setattr(user, field, value)
    db.commit()
    db.refresh(user)


def get_or_create_user(db: Session, openid: str, unionid: str | None = None,
                       from_user_id: int | None = None,
                       invite_code: str | None = None, source: str | None = None,
                       personal_from: int | None = None, entries=()) -> tuple[User, bool]:
    """Invitation is only recorded on signup. Commercial source stays pending until first payment."""
    from app.services.opc import ensure_user_invite_code
    from app.services.promotion import capture_first, resolve_entries

    targets, resolved_from = resolve_entries(db, entries, source, invite_code, from_user_id)
    if personal_from:
        resolved_from = personal_from

    stmt = (
        insert_ignore(db, User)
        .values(openid=openid, unionid=unionid, nickname="银龄生活家", city="",
                district="", community="", flower_balance=0, growth_value=0)
        .on_conflict_do_nothing(index_elements=["openid"])
        .returning(User.id)
    )
    new_id = db.execute(stmt).scalar_one_or_none()
    if new_id is not None:
        _carry_over_from_deleted(db, new_id, openid)
        db.commit()
        user = db.get(User, new_id)
        ensure_user_invite_code(db, user)
        if targets:
            db.flush()
            capture_first(db, user.id, targets)
        db.commit()
        bind_invitation(db, user, resolved_from)
        return user, True
    db.commit()
    user = db.scalars(select(User).where(User.openid == openid)).one()
    if not user.invite_code:
        ensure_user_invite_code(db, user)
        db.commit()
    if targets:
        capture_first(db, user.id, targets)
        db.commit()
    return user, False


def _carry_over_from_deleted(db: Session, new_id: int, openid: str) -> None:
    """A WeChat account that deleted earlier accounts signs up again: the new
    user takes over what deletion must not shed. A freeze stands when the most
    recent earlier account was frozen before it was deleted (it carried any
    older freeze itself, so an operator's unfreeze there is respected), and
    the earlier accounts' outstanding debt moves over, zeroed on the old rows
    so a later sign-up does not take it again. Runs in the inserting
    transaction; does not commit."""
    prior_ids = db.scalars(
        select(User.id).where(User.openid.like(deleted_openid_prefix(openid) + "%"), User.id != new_id)
    ).all()
    if not prior_ids:
        return
    users = lock_users(db, new_id, *prior_ids)
    user = users[new_id]
    latest = users[max(prior_ids)]
    if latest.frozen and latest.frozen_reason != DELETED_FREEZE_REASON:
        user.frozen = True
        user.frozen_reason = latest.frozen_reason
    owed = 0
    for old_id in sorted(prior_ids):
        old = users[old_id]
        if old.flower_debt > 0:
            debt, old.flower_debt = old.flower_debt, 0
            owed += debt
            apply_delta(db, old, 0, "admin_adjust", note=f"欠款 {debt} 朵转入重新注册的账号 #{new_id}")
    if owed:
        user.flower_debt += owed
        apply_delta(db, user, 0, "admin_adjust", note=f"承接已注销账号的欠款 {owed} 朵")
    db.flush()


def freeze_user(db: Session, user_id: int, frozen: bool, reason: str | None) -> User:
    """Freeze or unfreeze an account (spec §5「冻结账号」). Frozen accounts get no
    rewards, cannot like or submit, and their works leave the rankings;
    nothing withheld while frozen is paid on unfreezing. Takes the user lock
    so reward paths, which re-read `frozen` under it, see a settled value.
    Does not commit."""
    user = lock_user(db, user_id)
    if user.deleted_at is not None:
        raise bad_request("该用户已注销")
    user.frozen = frozen
    user.frozen_reason = reason if frozen else None
    db.flush()
    return user


# Orders the user still has a stake in: money or goods are in flight.
OPEN_ORDER_STATUSES = ("pending_payment", "pending_shipment", "shipped", "refunding")
DELETED_NICKNAME = "已注销用户"
DELETED_FREEZE_REASON = "用户已注销"
SHIPPING_UNREPORTED = "有订单的发货信息还在同步中，请稍后再注销"


def delete_account(db: Session, user_id: int) -> User:
    """Self-service account deletion (注销账号). Refused while an order is still
    open, has an after-sale case awaiting a decision or a shipment WeChat has
    not been told about. Wipes the profile,
    releases the openid (logging in again with the same WeChat account makes a
    brand-new user, kept only as a keyed hash so it is nobody's new invitee, takes
    over a freeze and debt, and cannot like again what an earlier account liked) and
    freezes the row so it earns nothing and its works leave the rankings. Ledger
    and order rows stay for bookkeeping. The user's works leave every public
    page (public_filter, get_submission) and lose the 视频号 identity and free
    text tied to them; service bookings and season reservations go, freeing
    their places. Commits. The caller removes the avatar and uploaded covers.

    Lock order is submissions -> users, as on the like and review paths, so
    the user's works are locked before the user row."""
    db.execute(
        select(Submission.id).where(Submission.user_id == user_id).order_by(Submission.id)
        .with_for_update(key_share=True)
    ).all()
    # Awards also lock the work before its author.
    db.execute(select(YanggeWork.id).where(YanggeWork.user_id == user_id)
               .order_by(YanggeWork.id).with_for_update()).all()
    user = lock_user(db, user_id)
    if user.deleted_at is not None:
        db.commit()
        return user
    open_orders = db.scalar(
        select(Order.id).where(Order.user_id == user.id, Order.status.in_(OPEN_ORDER_STATUSES)).limit(1)
    )
    if open_orders is not None:
        db.rollback()
        raise bad_request("你还有未完成的订单（待付款、待发货、已发货或退款中），处理完后再注销")
    order_ids = db.scalars(select(Order.id).where(Order.user_id == user.id)).all()
    if after_sales.any_open(db, order_ids):
        db.rollback()
        raise bad_request("你还有未处理完的售后申请，处理完后再注销")
    # Reporting a shipment to WeChat names the payer's openid, which deletion
    # scrubs: a report that failed could never be sent again afterwards.
    unreported = db.scalars(
        select(Order).where(
            Order.user_id == user.id, Order.status.in_(shipping.REPORTABLE_STATUSES),
            Order.shipping_reported.is_(False),
        )
    ).all()
    if any(shipping.report_needed(o) for o in unreported):
        db.rollback()
        raise bad_request(SHIPPING_UNREPORTED)
    user.openid = deleted_openid_prefix(user.openid) + str(user.id)
    user.unionid = None
    user.nickname = DELETED_NICKNAME
    user.accessibility = None
    user.avatar_url = None
    user.city = user.district = user.community = ""
    # A freeze from before deletion keeps its reason: signing up again with the
    # same WeChat account picks it up (see _carry_over_from_deleted).
    if not user.frozen:
        user.frozen_reason = DELETED_FREEZE_REASON
    user.frozen = True
    user.deleted_at = datetime.now(UTC)
    db.execute(
        update(Submission).where(Submission.user_id == user.id)
        .values(finder_nickname=None, finder_user_name=None, feed_token=None, description="",
                cover_url=case((Submission.cover_url.like(f"upload:submissions/{user.id}-%"), None),
                               else_=Submission.cover_url))
        .execution_options(synchronize_session=False)
    )
    from app.models import PromotionSource
    db.execute(delete(PromotionSource).where(PromotionSource.user_id == user.id))
    db.execute(delete(OpcApplication).where(OpcApplication.user_id == user.id))
    # A deleted account must not keep earning commission or binding new customers
    # with its code: new orders of its customers go to HOLD, as for any inactive
    # promoter, until an operator moves the identity to another user.
    db.execute(
        update(Promoter).where(Promoter.user_id == user.id).values(status="INACTIVE")
        .execution_options(synchronize_session=False)
    )
    db.execute(delete(ServiceBooking).where(ServiceBooking.user_id == user.id))
    db.execute(delete(SeasonReservation).where(SeasonReservation.user_id == user.id))
    db.execute(delete(YanggeReservation).where(YanggeReservation.user_id == user.id))
    # Keep stable work IDs for historical votes and awards. Rejected rows are outside
    # the unique video index, so an empty link can safely replace every deleted link.
    db.execute(update(YanggeWork).where(YanggeWork.user_id == user.id)
               .values(status="rejected", video_url="", feed_token=None, title="", cover="", reason="")
               .execution_options(synchronize_session=False))
    db.commit()
    return user

