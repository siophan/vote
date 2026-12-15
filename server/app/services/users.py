import logging
import unicodedata
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.errors import bad_request
from app.rules import normalize_city
from app.models import Order, SeasonReservation, ServiceBooking, Submission, User
from app.services import after_sales
from app.services.common import insert_ignore
from app.services.invitations import bind_invitation, deleted_openid_prefix
from app.services.ledger import lock_user


log = logging.getLogger(__name__)

# Characters a profile text field may never hold: controls, format characters
# (zero-width, bidi overrides, BOM), surrogates, private use, line/paragraph separators.
_FORBIDDEN_CATEGORIES = {"Cc", "Cf", "Cs", "Co", "Zl", "Zp"}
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


def _has_forbidden(text: str, categories: set[str]) -> bool:
    return any(
        unicodedata.category(ch) in categories and not (ch == ZWJ and _emoji_joiner(text, i))
        for i, ch in enumerate(text)
    )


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
                       invite_code: str | None = None) -> tuple[User, bool]:
    """Return (user, created). `created` is True only for the request that
    actually inserted the row."""
    from app.services.opc import bind_user_attribution, ensure_user_invite_code

    resolved_from = from_user_id
    if resolved_from is None and invite_code:
        inviter_id = db.scalar(select(User.id).where(User.invite_code == invite_code.strip()))
        if inviter_id is not None:
            resolved_from = inviter_id

    stmt = (
        insert_ignore(db, User)
        .values(openid=openid, unionid=unionid, nickname="银龄生活家", city="",
                district="", community="", flower_balance=0, growth_value=0)
        .on_conflict_do_nothing(index_elements=["openid"])
        .returning(User.id)
    )
    new_id = db.execute(stmt).scalar_one_or_none()
    if new_id is not None:
        db.commit()
        user = db.get(User, new_id)
        ensure_user_invite_code(db, user)
        if invite_code:
            bind_user_attribution(db, user.id, invite_code)
        db.commit()
        bind_invitation(db, user, resolved_from)
        return user, True
    db.commit()
    user = db.scalars(select(User).where(User.openid == openid)).one()
    if not user.invite_code:
        ensure_user_invite_code(db, user)
        db.commit()
    if invite_code:
        bind_user_attribution(db, user.id, invite_code)
        db.commit()
    return user, False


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


def delete_account(db: Session, user_id: int) -> User:
    """Self-service account deletion (注销账号). Refused while an order is still
    open or has an after-sale case awaiting a decision. Wipes the profile,
    releases the openid (logging in again with the same WeChat account makes a
    brand-new user, kept only as a keyed hash so it is nobody's new invitee) and
    freezes the row so it earns nothing and its works leave the rankings. Ledger
    and order rows stay for bookkeeping. The user's works leave every public
    page (public_filter, get_submission) and lose the 视频号 identity and free
    text tied to them; service bookings and season reservations go, freeing
    their places. Commits. The caller removes the avatar files.

    Lock order is submissions -> users, as on the like and review paths, so
    the user's works are locked before the user row."""
    db.execute(
        select(Submission.id).where(Submission.user_id == user_id).order_by(Submission.id)
        .with_for_update(key_share=True)
    ).all()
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
    user.openid = deleted_openid_prefix(user.openid) + str(user.id)
    user.unionid = None
    user.nickname = DELETED_NICKNAME
    user.accessibility = None
    user.avatar_url = None
    user.city = user.district = user.community = ""
    user.frozen = True
    user.frozen_reason = "用户已注销"
    user.deleted_at = datetime.now(UTC)
    db.execute(
        update(Submission).where(Submission.user_id == user.id)
        .values(finder_nickname=None, finder_user_name=None, feed_token=None, description="")
        .execution_options(synchronize_session=False)
    )
    db.execute(delete(ServiceBooking).where(ServiceBooking.user_id == user.id))
    db.execute(delete(SeasonReservation).where(SeasonReservation.user_id == user.id))
    db.commit()
    return user

