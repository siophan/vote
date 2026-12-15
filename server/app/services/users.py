from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import bad_request
from app.rules import normalize_city
from app.models import Order, User
from app.services import after_sales
from app.services.common import insert_ignore
from app.services.invitations import bind_invitation, deleted_openid_prefix
from app.services.ledger import lock_user


def update_profile(db: Session, user: User, changes: dict) -> None:
    if "nickname" in changes:
        nickname = (changes["nickname"] or "").strip()
        if not nickname:
            raise bad_request("昵称不能为空")
        user.nickname = nickname
    if "avatar_url" in changes:
        user.avatar_url = (changes["avatar_url"] or "").strip() or None
    if changes.get("city") is not None:
        user.city = normalize_city(changes["city"])
    for field in ("district", "community"):
        if field in changes and changes[field] is not None:
            setattr(user, field, changes[field].strip())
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
    and order rows stay for bookkeeping. Commits."""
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
    db.commit()
    return user
