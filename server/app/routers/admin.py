from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.deps import DB, get_current_admin, CurrentAdmin
from app.models import Season, WorkControl
from app.errors import bad_request, not_found
from app.services.after_sales import PREFIX, OPEN, attach_cases
from app.models import AdminAccount, AdminAudit, AppSetting, Event, FlowerLedger, Like, Order, Payment, Submission, User
from app.routers.common import Pagination
from app.rules import today_start_utc
from app.schemas import (
    AdjustIn, MePatch,
    AdminUserOut,
    EventAdminOut,
    EventPatch,
    FeedPatch,
    LedgerPage, LedgerEntryOut,
    OrderAdminOut,
    OrderOut,
    Page,
    PaymentOut,
    ReviewIn,
    ExpressCompanyOut,
    ShipIn,
    StatsOut,
    SubmissionOut,
)
from app.services.events import get_event_or_404
from app.services.ledger import apply_delta, lock_user
from app.services.users import update_profile
from app.services.seasons import configured_event, validate_deadlines
from app.zones import zone_event
from app.services.payments import (
    REFUND_PROCESSING_STUCK_AFTER,
    REFUND_STUCK_AFTER,
    refund_offline_allowed,
    refund_retryable,
)
from app.services.shipping import EXPRESS_COMPANIES, report_needed, report_shipping, ship_order
from app.services.presenters import aware, event_out, ledger_out, order_out, submission_out, user_out
from app.services.submissions import review_submission, update_feed_info

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(get_current_admin)])

SUBMISSION_STATUSES = {"pending", "approved", "rejected"}
ORDER_STATUSES = {
    "pending_shipment", "shipped", "completed", "cancelled",
    "pending_payment", "closed", "refunding", "refunded",
}
USER_NOT_FOUND = "用户不存在"

PG = Annotated[Pagination, Depends()]


def _page(db: DB, stmt, pg: Pagination, *order_by):
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = db.scalars(stmt.order_by(*order_by).offset(pg.offset).limit(pg.page_size)).unique().all()
    return rows, total


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# ---------- overview ----------


@router.get("/stats", response_model=StatsOut, response_model_exclude_none=True)
def admin_stats(db: DB) -> StatsOut:
    since = today_start_utc()

    def count(stmt) -> int:
        return db.scalar(stmt) or 0

    return StatsOut(
        pending_after_sales=count(select(func.count()).select_from(AppSetting).where(
            AppSetting.key.startswith(PREFIX), AppSetting.value["status"].as_string().in_(OPEN))) or None,
        pending_submissions=count(select(func.count()).select_from(Submission).where(Submission.status == "pending", Submission.id.not_in(select(WorkControl.work_id).where(WorkControl.recycled)))),
        pending_shipments=count(select(func.count()).select_from(Order).where(Order.status == "pending_shipment")),
        users_today=count(select(func.count()).select_from(User).where(User.created_at >= since)),
        flowers_today=count(
            select(func.coalesce(func.sum(FlowerLedger.delta), 0))
            .where(FlowerLedger.created_at >= since, FlowerLedger.delta > 0)
        ),
        likes_today=count(
            select(func.count()).select_from(Like).where(Like.created_at >= since, Like.status == "valid")
        ),
        risk_pending=count(select(func.count()).select_from(Submission).where(Submission.risk_flag.is_(True))),
        refund_abnormal=count(_refund_abnormal_count()),
    )


def _refund_abnormal_count():
    """`refunding` orders an operator should look at: the latest refund row failed, ended
    abnormal, or is stuck (`pending` for 10 minutes / `processing` for 72 hours since its last
    change). Disputed confirmations also need attention but cannot be retried."""
    now = datetime.now(UTC)
    latest = (
        select(func.max(Payment.id))
        .where(Payment.order_id == Order.id, Payment.kind == "refund")
        .correlate(Order).scalar_subquery()
    )
    return (
        select(func.count()).select_from(Order)
        .join(Payment, Payment.id == latest)
        .where(
            Order.status == "refunding",
            or_(
                Payment.status.in_(("failed", "abnormal", "mismatch")),
                and_(Payment.status == "pending", Payment.updated_at <= now - REFUND_STUCK_AFTER),
                and_(Payment.status == "processing", Payment.updated_at <= now - REFUND_PROCESSING_STUCK_AFTER),
            ),
        )
    )


# ---------- submissions ----------


@router.get("/submissions", response_model=Page[SubmissionOut])
def admin_submissions(db: DB, pg: PG, status: str = "pending", q: str = "") -> Page[SubmissionOut]:
    stmt = select(Submission)
    if status in SUBMISSION_STATUSES:
        stmt = stmt.where(Submission.status == status)
    q = q.strip()
    if q:
        author_ids = select(User.id).where(User.nickname.ilike(_like(q), escape="\\"))
        stmt = stmt.where(or_(Submission.title.ilike(_like(q), escape="\\"), Submission.user_id.in_(author_ids)))
    # pending: oldest first (review queue); otherwise newest first
    order = Submission.id.asc() if status == "pending" else Submission.id.desc()
    subs, total = _page(db, stmt, pg, order)
    return Page(items=[submission_out(s, private=True) for s in subs], total=total)


@router.post("/submissions/{submission_id}/review", response_model=SubmissionOut)
def admin_review(submission_id: int, data: ReviewIn, db: DB, actor: CurrentAdmin) -> SubmissionOut:
    return submission_out(review_submission(db, submission_id, data, actor), private=True)


@router.patch("/submissions/{submission_id}", response_model=SubmissionOut)
def admin_patch_submission(submission_id: int, data: FeedPatch, db: DB, actor: CurrentAdmin) -> SubmissionOut:
    return submission_out(update_feed_info(db, submission_id, data, actor), private=True)


# ---------- orders ----------


def order_admin_out(o: Order) -> OrderAdminOut:
    refunds = [p for p in o.payments if p.kind == "refund"]
    latest = max(refunds, key=lambda p: p.id) if refunds and o.status == "refunding" else None
    return OrderAdminOut(
        **order_out(o).model_dump(),
        user_id=o.user_id,
        user_nickname=o.user.nickname,
        out_trade_no=o.out_trade_no,
        transaction_id=o.transaction_id,
        payments=[
            PaymentOut(
                kind=p.kind, out_no=p.out_no, amount=p.amount, status=p.status, wx_id=p.wx_id,
                created_at=aware(p.created_at),
                wechat_after_offline=isinstance(p.notify_raw, dict) and "wechat_after_offline" in p.notify_raw,
            )
            for p in o.payments
        ],
        refund_retryable=refund_retryable(latest, datetime.now(UTC)),
        refund_offline_allowed=refund_offline_allowed(latest),
        refund_mismatch=latest is not None and latest.status == "mismatch",
        logistics_type=o.logistics_type,
        express_company=o.express_company,
        shipping_reported=o.shipping_reported,
        shipping_report_error=o.shipping_report_error,
        shipping_report_needed=report_needed(o),
    )


@router.get("/orders", response_model=Page[OrderAdminOut])
def admin_orders(db: DB, pg: PG, status: str = "pending_shipment") -> Page[OrderAdminOut]:
    stmt = select(Order)
    if status in ORDER_STATUSES:
        stmt = stmt.where(Order.status == status)
    order = Order.id.asc() if status == "pending_shipment" else Order.id.desc()
    if status in ("after_sale", "after_history"):
        stmt = stmt.join(AppSetting, AppSetting.key == PREFIX + cast(Order.id, String))
        if status == "after_sale":
            stmt = stmt.where(AppSetting.value["status"].as_string().in_(OPEN))
        order = AppSetting.updated_at.desc()
    orders, total = _page(db, stmt, pg, order, *([Order.id.desc()] if status.startswith("after_") else []))
    return Page(items=attach_cases(db, [order_admin_out(o) for o in orders]), total=total)


@router.post("/orders/{order_id}/ship", response_model=OrderAdminOut)
def admin_ship(order_id: int, db: DB, data: ShipIn | None = None) -> OrderAdminOut:
    return order_admin_out(ship_order(db, order_id, data or ShipIn()))


@router.post("/orders/{order_id}/report-shipping", response_model=OrderAdminOut)
def admin_report_shipping(order_id: int, db: DB) -> OrderAdminOut:
    """Report (again) a shipped cash order's shipping info to WeChat."""
    return order_admin_out(report_shipping(db, order_id))


@router.get("/express-companies", response_model=list[ExpressCompanyOut])
def admin_express_companies() -> list[ExpressCompanyOut]:
    return [ExpressCompanyOut(code=c, name=n) for c, n in EXPRESS_COMPANIES.items()]


# ---------- events ----------


def event_admin_out(e: Event) -> EventAdminOut:
    return EventAdminOut(**event_out(e).model_dump(), featured=e.featured, sort_order=e.sort_order)


@router.get("/events", response_model=Page[EventAdminOut])
def admin_events(db: DB, pg: PG, q: str = "", category: str = "", featured: bool = False) -> Page[EventAdminOut]:
    stmt = select(Event).where(configured_event(published=False) | zone_event())
    q = q.strip()
    if q:
        stmt = stmt.where(Event.title.ilike(_like(q), escape="\\"))
    if category:
        stmt = stmt.where(Event.category == category)
    if featured:
        stmt = stmt.where(Event.featured.is_(True))
    events, total = _page(db, stmt, pg, Event.sort_order, Event.id)
    return Page(items=[event_admin_out(e) for e in events], total=total)


@router.patch("/events/{event_id}", response_model=EventAdminOut)
def admin_patch_event(event_id: int, data: EventPatch, db: DB) -> EventAdminOut:
    event = get_event_or_404(db, event_id)
    changes = data.model_dump(exclude_unset=True)
    if "voting_ends_at" in changes:
        db.refresh(event, with_for_update=True)
        period = db.get(Season, event.season_id, with_for_update=True) if event.season_id else None
        # The legacy early-stop action closes implicit registration too.
        validate_deadlines(event.registration_ends_at or data.voting_ends_at, data.voting_ends_at, period)
    cover = changes.pop("cover_url", None)
    if cover is not None:
        cover = cover.strip()
        base = get_settings().ASSET_BASE_URL
        event.cover = cover[len(base):] if cover.startswith(base) else cover
    for field, value in changes.items():
        if value is not None or field == "voting_ends_at":  # null reopens voting
            setattr(event, field, aware(value) if field == "voting_ends_at" and value is not None else value)
    db.commit()
    db.refresh(event)
    return event_admin_out(event)


# ---------- users & flowers ----------


def user_admin_out(db: DB, u: User) -> AdminUserOut:
    return AdminUserOut(**user_out(db, u).model_dump(), openid=u.openid, frozen_reason=u.frozen_reason)


USER_DELETED = "该用户已注销"


def _user_or_404(db: DB, user_id: int, *, allow_deleted: bool = False) -> User:
    """The user, or 404. Deleted (注销) accounts are refused with 400 unless
    `allow_deleted`: only read-only views may look at them, so no grant,
    debt waiver or freeze change ever lands on a closed account."""
    user = db.get(User, user_id)
    if user is None:
        raise not_found(USER_NOT_FOUND)
    if user.deleted_at is not None and not allow_deleted:
        raise bad_request(USER_DELETED)
    return user


@router.get("/users", response_model=Page[AdminUserOut])
def admin_users(db: DB, pg: PG, q: str = "") -> Page[AdminUserOut]:
    stmt = select(User)
    q = q.strip()
    if q:
        cond = User.nickname.ilike(_like(q), escape="\\")
        if q.isdigit():
            cond = or_(cond, User.id == int(q))
        stmt = stmt.where(cond)
    users, total = _page(db, stmt, pg, User.id.desc())
    return Page(items=[user_admin_out(db, u) for u in users], total=total)


@router.patch("/users/{user_id}/profile",response_model=AdminUserOut)
def update_member_profile(user_id: int, data: MePatch, db: DB):
    user = _user_or_404(db,user_id)
    update_profile(db,user,data.model_dump(exclude_unset=True))
    return user_admin_out(db,user)


class AdminLedgerEntry(LedgerEntryOut):
    rule_version_id: int | None
    ref_type: str | None
    ref_id: int | None
    operator: str | None = None  # admin username behind a manual adjustment


class AdminLedgerPage(LedgerPage):
    items: list[AdminLedgerEntry]


@router.get("/users/{user_id}/ledger", response_model=AdminLedgerPage)
def admin_user_ledger(user_id: int, db: DB, pg: PG) -> LedgerPage:
    user = _user_or_404(db, user_id, allow_deleted=True)
    stmt = select(FlowerLedger).where(FlowerLedger.user_id == user.id)
    entries, total = _page(db, stmt, pg, FlowerLedger.id.desc())
    admin_ids = {e.ref_id for e in entries if e.ref_type == "admin" and e.ref_id is not None}
    names = dict(db.execute(select(AdminAccount.id, AdminAccount.username).where(AdminAccount.id.in_(admin_ids))).all()) if admin_ids else {}
    return AdminLedgerPage(balance=user.flower_balance, debt=user.flower_debt, items=[AdminLedgerEntry(**ledger_out(e).model_dump(), rule_version_id=e.rule_version_id,ref_type=e.ref_type,ref_id=e.ref_id,
                                                                                                     operator=names.get(e.ref_id) if e.ref_type == "admin" else None) for e in entries], total=total)


class AdminAdjustIn(AdjustIn):
    # One id per operator intent (the console makes one per form and reuses it
    # on retry), so a double click or a resent request never grants twice.
    request_id: str | None = Field(default=None, min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


ADJUST_ID_REUSED = "该请求编号已用于另一笔调整，请刷新后重试"


def _note_audit(db: DB, actor: AdminAccount, user_id: int, delta: int) -> None:
    """Add the amount to the audit row `get_current_admin` queued for this request."""
    path = f"users/{user_id}/flowers"
    for row in db.new:
        if isinstance(row, AdminAudit) and row.actor_id == actor.id and row.resource == path:
            row.resource = f"{path} {delta:+d}"[:255]


@router.post("/users/{user_id}/flowers", response_model=AdminUserOut)
def admin_adjust_flowers(user_id: int, data: AdminAdjustIn, db: DB, actor: CurrentAdmin) -> AdminUserOut:
    _user_or_404(db, user_id)
    user = lock_user(db, user_id)
    if user.deleted_at is not None:  # deleted between the check and the lock
        raise bad_request(USER_DELETED)
    _note_audit(db, actor, user_id, data.delta)
    idem_key = f"admin-adjust:{data.request_id}" if data.request_id else None

    def replay() -> AdminUserOut | None:
        done = db.scalars(select(FlowerLedger).where(FlowerLedger.idem_key == idem_key)).first() if idem_key else None
        if done is None:
            return None
        if done.user_id != user_id or done.delta != data.delta:
            raise bad_request(ADJUST_ID_REUSED)
        db.commit()  # keeps the audit row of the resend
        db.refresh(user)
        return user_admin_out(db, user)

    if (out := replay()) is not None:
        return out
    try:
        with db.begin_nested():
            apply_delta(db, user, data.delta, "admin_adjust", ref_type="admin", ref_id=actor.id,
                        idem_key=idem_key, note=data.note)
    except IntegrityError:
        # A concurrent resend for another user won the key (same-user resends
        # are serialised by the lock and caught by `replay` above).
        if (out := replay()) is not None:
            return out
        raise
    db.commit()
    db.refresh(user)
    return user_admin_out(db, user)
