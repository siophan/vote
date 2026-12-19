"""Turn ORM rows into the contract shapes defined in docs/design.md."""

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Enrollment, Event, FlowerLedger, Order, Product, Submission, User
from app.rules import ORDER_STATUS_TEXT, REASON_TEXT, asset_url, level_info
from app.services.images import work_cover_url
from app.services.levels import member_levels
from app.services.pricing import deduction_cap
from app.services.seasons import registration_deadline
from app.schemas import (
    Address,
    AuthorOut,
    EventOut,
    LedgerEntryOut,
    OrderOut,
    ProductOut,
    StoreProductOut,
    SubmissionOut,
    UserOut,
)


def aware(dt: datetime) -> datetime:
    """Normalise to UTC (SQLite returns naive datetimes, Postgres returns the session tz)."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def user_out(db: Session, user: User) -> UserOut:
    level_name, next_name, next_value = level_info(user.growth_value,member_levels(db))
    enrolled = db.scalar(select(func.count()).select_from(Enrollment).where(Enrollment.user_id == user.id)) or 0
    submitted, received_likes = db.execute(
        select(func.count(), func.sum(Submission.like_count).filter(Submission.status == "approved"))
        .where(Submission.user_id == user.id)
    ).one()
    from app.services.promotion import share_source
    return UserOut(
        share_source=share_source(db, user),
        id=user.id,
        nickname=user.nickname,
        avatar_url=user.avatar_url,
        city=user.city,
        district=user.district,
        community=user.community,
        flower_balance=user.flower_balance,
        growth_value=user.growth_value,
        level_name=level_name,
        next_level_name=next_name,
        next_level_value=next_value,
        enrolled_count=enrolled,
        submission_count=submitted,
        received_like_count=received_likes or 0,
        flower_debt=user.flower_debt,
        frozen=user.frozen,
        invite_code=user.invite_code,
        created_at=aware(user.created_at),
    )


def event_out(event: Event, enrolled: bool = False, *, flower_enabled: bool = True) -> EventOut:
    prize = event.reward_product
    deadline = registration_deadline(event)
    available = flower_enabled and prize and prize.active and prize.storefront and not prize.cash_price
    return EventOut(
        id=event.id,
        title=event.title,
        subtitle=event.subtitle,
        category=event.category,
        badge_url=asset_url(event.badge_image),
        desc=event.desc,
        geo=event.geo,
        status_text="报名已截止" if deadline and deadline <= datetime.now(UTC) else event.status_text,
        emoji=event.emoji,
        icon_key=event.icon_key,
        cover_url=asset_url(event.cover),
        heat=event.heat,
        participant_count=event.participant_count,
        flower_count=event.like_count,
        like_count=event.like_count,
        voting_ends_at=aware(event.voting_ends_at) if event.voting_ends_at else None,
        registration_ends_at=aware(deadline) if deadline else None,
        reward_product_id=prize.id if available else None,
        reward_text=(f"{prize.name} · {prize.price} 朵" if available else ("" if event.reward_product_id or not flower_enabled else event.reward_text)),
        ai_allowed=event.ai_allowed,
        ai_label=event.ai_label,
        track=event.track,
        video_status=event.video_status,
        enrolled=enrolled,
        is_regular=event.is_regular,
        topic_tag=event.topic_tag,
        interactive_tag=event.interactive_tag,
        share_template=event.share_template,
    )


def submission_out(sub: Submission, liked: bool = False, rank: int | None = None, *,
                   private: bool = False) -> SubmissionOut:
    a = sub.author
    return SubmissionOut(
        is_demo=a.is_demo,
        entry_group=sub.entry_group or sub.event.geo,
        share_count=sub.share_count,
        id=sub.id,
        event_id=sub.event_id,
        event_title=sub.event.title,
        title=sub.title,
        description=sub.description,
        submit_mode=sub.submit_mode,
        finder_nickname=sub.finder_nickname,
        video_url=sub.video_url or "",
        cover_url=work_cover_url(sub, private=private),
        finder_user_name=sub.finder_user_name,
        feed_id=sub.feed_id,
        feed_token=sub.feed_token,
        status=sub.status,
        reject_reason=sub.reject_reason,
        like_count=sub.like_count,
        flower_count=sub.like_count,
        liked=liked,
        rank=rank,
        author=AuthorOut(id=a.id, nickname=a.nickname, avatar_url=a.avatar_url, city=a.city),
        created_at=aware(sub.created_at),
    )


def ledger_out(entry: FlowerLedger) -> LedgerEntryOut:
    return LedgerEntryOut(
        id=entry.id,
        delta=entry.delta,
        reason=entry.reason,
        reason_text=REASON_TEXT.get(entry.reason, entry.reason),
        balance_after=entry.balance_after,
        note=entry.note,
        created_at=aware(entry.created_at),
    )


def store_product_out(p: Product, store_category: str) -> StoreProductOut:
    return StoreProductOut(**product_out(p).model_dump(), store_category=store_category,
                           display_tag=p.display_tag, is_new=p.is_new, direct_supply=p.direct_supply)


def product_out(p: Product) -> ProductOut:
    return ProductOut(
        id=p.id,
        name=p.name,
        subtitle=p.subtitle,
        reward_desc=p.reward_desc,
        category=p.category,
        kind=p.kind,
        price=p.price,
        image_url=asset_url(p.image),
        stock=p.stock,
        featured=p.featured,
        cash_price=p.cash_price,
        max_deduct_cash=deduction_cap(p),
        storefront=p.storefront,
        list_price=p.list_price,
    )


def order_out(o: Order) -> OrderOut:
    return OrderOut(
        id=o.id,
        product=product_out(o.product),
        quantity=o.quantity,
        total_price=o.total_price,
        status=o.status,
        status_text=ORDER_STATUS_TEXT.get(o.status, o.status),
        address=Address(**o.address) if o.address else None,
        tracking_no=o.tracking_no,
        created_at=aware(o.created_at),
        cash_total=o.cash_total,
        deduct_cash=o.deduct_cash,
        deduct_flowers=o.deduct_flowers,
        pay_amount=o.pay_amount,
        has_finance=bool(o.finance),
        buyer_shipping_cents=o.finance.basis["freight"] if o.finance and o.abnormal_receipt is None else 0,
        actual_paid_cents=o.pay_amount if o.paid_at else o.abnormal_receipt,
        refund_cents=(o.abnormal_receipt if o.status == "refunded" and o.abnormal_receipt is not None else
                      o.finance.refunded if o.finance else o.pay_amount if o.status == "refunded" else 0),
        expire_at=aware(o.expire_at) if o.expire_at else None,
        paid_at=aware(o.paid_at) if o.paid_at else None,
        completed_at=aware(o.completed_at) if o.completed_at else None,
        shipped_at=aware(o.shipped_at) if o.shipped_at else None,
    )
