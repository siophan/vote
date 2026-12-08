from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    select,
)
from sqlalchemy import text
from sqlalchemy.orm import column_property, Mapped, mapped_column, relationship

from app.db import Base
from app.rules import china_day


def utcnow() -> datetime:
    return datetime.now(UTC)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class User(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("flower_balance >= 0", name="flower_balance_non_negative"),
        CheckConstraint("flower_debt >= 0", name="flower_debt_non_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    openid: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    unionid: Mapped[str | None] = mapped_column(String(64))
    nickname: Mapped[str] = mapped_column(String(40), nullable=False, default="银龄生活家")
    accessibility: Mapped[dict | None] = mapped_column(JSON)
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    city: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    district: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    community: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    flower_balance: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    growth_value: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Clawback that could not be fully deducted; repaid from future rewards.
    flower_debt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Frozen: no rewards, no likes, no submissions.
    frozen: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    frozen_reason: Mapped[str | None] = mapped_column(String(200))
    # Set when the user deletes the account (注销): personal fields are wiped,
    # the openid is released and old tokens stop working.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Season(Base):
    __tablename__ = "seasons"
    sort_order: Mapped[int] = mapped_column(Integer,default=0,server_default="0")
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(40), nullable=False)
    publication: Mapped[str] = mapped_column(String(16), default="published", server_default="published")
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date] = mapped_column(Date, nullable=False)


class SeasonEntry(Base):
    """A currently configured event in its parent season."""
    __tablename__ = "season_entries"
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), primary_key=True)


class ZoneEntry(Base):
    """An event in a standing zone (e.g. 大秧歌), open outside the seasonal programme; see app/zones.py."""
    __tablename__ = "zone_entries"
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), primary_key=True)
    zone: Mapped[str] = mapped_column(String(20), nullable=False)


class SeasonReservation(Base):
    __tablename__ = "season_reservations"
    season_id: Mapped[int] = mapped_column(ForeignKey("seasons.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)


class WorkReferral(Base):
    """An attributed share opened by a distinct signed-in recipient."""
    __tablename__ = "work_referrals"
    work_id: Mapped[int] = mapped_column(ForeignKey("submissions.id"), primary_key=True)
    sender_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    viewer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)


class Event(TimestampMixin, Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(100), nullable=False)
    season_id: Mapped[int | None] = mapped_column(ForeignKey("seasons.id"), index=True)
    desc: Mapped[str] = mapped_column(Text, nullable=False, default="")
    geo: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    status_text: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    emoji: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    icon_key: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    # Either a bare file name under ASSET_BASE_URL, or an absolute URL.
    cover: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    heat: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    participant_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    like_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    entry_groups: Mapped[list | None] = mapped_column(JSON)
    registration_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reward_product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    reward_product: Mapped["Product | None"] = relationship(lazy="selectin")
    voting_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reward_text: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    ai_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ai_label: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    track: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    video_status: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    featured: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)



class Enrollment(Base):
    __tablename__ = "enrollments"
    __table_args__ = (UniqueConstraint("user_id", "event_id", name="uq_enrollments_user_event"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


LIVE_SUBMISSION = text("status <> 'rejected'")


class Submission(TimestampMixin, Base):
    __tablename__ = "submissions"
    # One video backs at most one live submission (see ensure_video_unused).
    __table_args__ = (
        Index("uq_submissions_live_video", "video_url", unique=True,
              postgresql_where=LIVE_SUBMISSION, sqlite_where=LIVE_SUBMISSION),
        CheckConstraint("interaction_flowers <= 1000", name="interaction_flowers_cap"),
        Index("ix_submissions_event_status_like_count", "event_id", "status", text("like_count DESC")),
        Index("ix_submissions_user_upload_day", "user_id", "upload_day"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    entry_group: Mapped[str | None] = mapped_column(String(40))
    cover_url: Mapped[str | None] = mapped_column(String(500))
    video_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    finder_user_name: Mapped[str | None] = mapped_column(String(100))
    feed_id: Mapped[str | None] = mapped_column(String(200))
    feed_token: Mapped[str | None] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    reject_reason: Mapped[str | None] = mapped_column(String(200))
    flower_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    approval_bonus_granted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Beijing calendar day of the upload.
    upload_day: Mapped[date] = mapped_column(Date, nullable=False, default=china_day)
    # Valid likes; drives ranking, never capped.
    like_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Likes + shares rewards already paid for this work (capped by like.work_cap).
    interaction_flowers: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    upload_rewarded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    risk_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_like_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    share_count = column_property(select(func.count(WorkReferral.viewer_id))
                                  .where(WorkReferral.work_id == id).correlate_except(WorkReferral).scalar_subquery())

    author: Mapped[User] = relationship(lazy="joined", innerjoin=True)
    event: Mapped[Event] = relationship(lazy="joined", innerjoin=True)


class FlowerGift(Base):
    __tablename__ = "flower_gifts"

    id: Mapped[int] = mapped_column(primary_key=True)
    sender_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    receiver_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    submission_id: Mapped[int] = mapped_column(ForeignKey("submissions.id"), index=True, nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class FlowerRuleVersion(Base):
    """Append-only; the row with the highest id is the live rule set."""

    __tablename__ = "flower_rule_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    rules: Mapped[dict] = mapped_column(JSON, nullable=False)
    note: Mapped[str] = mapped_column(String(200), nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("admin_accounts.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class FlowerLedger(Base):
    __tablename__ = "flower_ledger"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    delta: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    balance_after: Mapped[int] = mapped_column(Integer, nullable=False)
    ref_type: Mapped[str | None] = mapped_column(String(32))
    ref_id: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(200))
    idem_key: Mapped[str | None] = mapped_column(String(100), unique=True)
    rule_version_id: Mapped[int | None] = mapped_column(ForeignKey("flower_rule_versions.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Product(TimestampMixin, Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("stock >= 0", name="stock_non_negative"),
        CheckConstraint("cash_price >= 0", name="cash_price_non_negative"),
        CheckConstraint("max_deduct_cash >= 0", name="max_deduct_non_negative"),
        CheckConstraint("cash_price = 0 OR max_deduct_cash < cash_price", name="max_deduct_lt_cash_price"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    subtitle: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    reward_desc: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    category: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="goods")
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    image: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    stock: Mapped[int] = mapped_column(Integer, nullable=False, default=999)
    featured: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Cents. > 0 makes it a cash product; max_deduct_cash is the flower-deduction cap (0 = none).
    cash_price: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_deduct_cash: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    storefront: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    list_price: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


class RedemptionSelection(Base):
    __tablename__ = "redemption_selections"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)


class ServiceItem(Base):
    __tablename__ = "service_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(100))
    content: Mapped[dict] = mapped_column(JSON)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    submission_id: Mapped[int | None] = mapped_column(ForeignKey("submissions.id"))
    demo_key: Mapped[str | None] = mapped_column(String(40), unique=True)


class ServiceBooking(TimestampMixin, Base):
    __tablename__ = "service_bookings"
    item_id: Mapped[int] = mapped_column(ForeignKey("service_items.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    party_size: Mapped[int] = mapped_column(Integer, default=1)


class Order(TimestampMixin, Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    unit_price: Mapped[int] = mapped_column(Integer, nullable=False)
    total_price: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    address: Mapped[dict | None] = mapped_column(JSON)
    tracking_no: Mapped[str | None] = mapped_column(String(64))
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Cash mall (amounts in cents). total_price stays "flowers consumed by this order".
    cash_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    deduct_cash: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    deduct_flowers: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    pay_amount: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    flower_rate: Mapped[int | None] = mapped_column(Integer)
    out_trade_no: Mapped[str | None] = mapped_column(String(32), unique=True)
    transaction_id: Mapped[str | None] = mapped_column(String(64))
    prepay_id: Mapped[str | None] = mapped_column(String(64))
    prepay_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expire_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    refunded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    shipping_reported: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # 发货信息管理 (upload_shipping_info): 1 快递 / 2 同城配送 / 3 虚拟商品 / 4 用户自提; cash orders only.
    logistics_type: Mapped[int | None] = mapped_column(Integer)
    express_company: Mapped[str | None] = mapped_column(String(16))  # WeChat delivery_id, e.g. SF
    shipping_report_error: Mapped[str | None] = mapped_column(String(200))

    product: Mapped[Product] = relationship(lazy="joined", innerjoin=True)
    user: Mapped[User] = relationship(lazy="joined", innerjoin=True)
    payments: Mapped[list["Payment"]] = relationship(
        lazy="selectin", order_by="Payment.id", back_populates="order"
    )

    @property
    def is_cash(self) -> bool:
        return self.cash_total > 0


class Payment(TimestampMixin, Base):
    """One row per WeChat pay / refund request."""

    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # pay / refund
    out_no: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    # pending / processing (refund accepted by WeChat) / success / closed / failed / abnormal
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    wx_id: Mapped[str | None] = mapped_column(String(64))
    notify_raw: Mapped[dict | None] = mapped_column(JSON)

    order: Mapped[Order] = relationship(back_populates="payments", lazy="raise")


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[object] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class AdminAccount(TimestampMixin, Base):
    """Operator console identity and assigned role."""
    role: Mapped[str] = mapped_column(String(20), default="admin", server_default="admin")

    __tablename__ = "admin_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    password_hash: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Bumped on password change / deactivation; tokens carrying an older value are rejected.
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_logins: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AdminAudit(Base):
    __tablename__ = "admin_audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("admin_accounts.id"))
    role: Mapped[str] = mapped_column(String(20))
    method: Mapped[str] = mapped_column(String(8))
    resource: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Like(Base):
    __tablename__ = "likes"
    __table_args__ = (
        UniqueConstraint("user_id", "submission_id", name="uq_likes_user_submission"),
        Index("ix_likes_submission_id_created_at", "submission_id", "created_at"),
        Index("ix_likes_user_id_day", "user_id", "day"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    submission_id: Mapped[int] = mapped_column(ForeignKey("submissions.id"), nullable=False)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), nullable=False)
    sharer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="valid")  # valid / invalid
    invalid_reason: Mapped[str | None] = mapped_column(String(200))
    # Bumped on every restore so reward idem keys differ per generation.
    generation: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DailyCheckin(Base):
    __tablename__ = "daily_checkins"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class CreationDay(Base):
    """A Beijing day (by upload_day) with an approved submission; drives the streak."""

    __tablename__ = "creation_days"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("submissions.id"), nullable=False)
    streak_pos: Mapped[int] = mapped_column(Integer, nullable=False)
    awarded: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


class Invitation(Base):
    __tablename__ = "invitations"

    invitee_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    inviter_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")  # pending / rewarded / invalid
    first_submission_id: Mapped[int | None] = mapped_column(ForeignKey("submissions.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    rewarded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
