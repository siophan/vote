from datetime import datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, Field, field_validator

from app.admin_roles import Role
from app.services.flower_rules import (
    CheckinRules,
    FlowerRules,
    InviteRules,
    LikeRules,
    ShareRules,
    StreakRules,
    UploadRules,
)

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int


# ---------- requests ----------


class PromotionEntry(BaseModel):
    source: str | None = Field(default=None, max_length=32)
    invite_code: str | None = Field(default=None, max_length=32)


class LoginIn(BaseModel):
    entries: list[PromotionEntry] = Field(default_factory=list, max_length=16)
    personal_from: int | None = Field(default=None, gt=0, le=2147483647)
    source: str | None = Field(default=None, max_length=32)
    code: str = ""
    dev_openid: str | None = None
    from_user_id: int | None = None
    invite_code: str | None = Field(default=None, max_length=32)


class MePatch(BaseModel):
    nickname: str | None = Field(default=None, max_length=40)
    avatar_url: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, max_length=40)
    district: str | None = Field(default=None, max_length=40)
    community: str | None = Field(default=None, max_length=80)


class SubmissionIn(BaseModel):
    entry_group: str | None = Field(default=None, max_length=40)
    event_id: int
    title: str = Field(max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    submit_mode: Literal["link", "platform_find"] = "link"
    finder_nickname: str | None = Field(default=None, max_length=80)
    video_url: str | None = Field(default=None, max_length=1000)


class LikeIn(BaseModel):
    from_user_id: int | None = None  # whose share link brought the liker


class Address(BaseModel):
    name: str = Field(default="", max_length=40)
    phone: str = Field(default="", max_length=20)
    province: str = Field(default="", max_length=40)
    city: str = Field(default="", max_length=40)
    district: str = Field(default="", max_length=40)
    detail: str = Field(default="", max_length=200)


class ConfirmedQuote(BaseModel):
    buyer_id: int | None = Field(default=None, strict=True, gt=0)
    source_version: str | None = Field(default=None, max_length=100)
    cash_total: int
    deduct_cash: int
    deduct_flowers: int
    pay_amount: int
    flower_rate: int


class OrderIn(BaseModel):
    expected_quote: ConfirmedQuote | None = None
    request_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{8,64}$")
    product_id: int
    from_selection: bool = False
    expected_price: int | None = Field(default=None, ge=0)
    quantity: int = 1
    address: Address | None = None
    use_flowers: bool = True  # cash products only: deduct flowers up to the product's cap


class ReviewIn(BaseModel):
    revision: int | None = Field(default=None, ge=0)
    cover_url: str | None = Field(default=None, max_length=500)
    action: Literal["approve", "reject"]
    reason: str | None = Field(default=None, max_length=200)
    video_url: str | None = Field(default=None, max_length=1000)
    finder_user_name: str | None = Field(default=None, max_length=100)
    feed_id: str | None = Field(default=None, max_length=200)
    feed_token: str | None = Field(default=None, max_length=1000)


class FeedPatch(BaseModel):
    revision: int | None = Field(default=None, ge=0)
    title: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    entry_group: str | None = Field(default=None, max_length=40)
    cover_url: str | None = Field(default=None, max_length=500)
    video_url: str | None = Field(default=None, max_length=1000)
    finder_user_name: str | None = Field(default=None, max_length=100)
    feed_id: str | None = Field(default=None, max_length=200)
    feed_token: str | None = Field(default=None, max_length=1000)


class AdminLoginIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


class AdminAccountIn(BaseModel):
    role: Role = "admin"
    username: str = Field(max_length=64)
    display_name: str = Field(default="", max_length=40)
    password: str = Field(max_length=256)


class AdminAccountPatch(BaseModel):
    role: Role | None = None
    display_name: str | None = Field(default=None, max_length=40)
    is_active: bool | None = None


class AdminPasswordChangeIn(BaseModel):
    old_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class AdminPasswordResetIn(BaseModel):
    new_password: str = Field(max_length=256)


class AdjustIn(BaseModel):
    delta: int = Field(ge=-100000, le=100000)
    note: str = Field(max_length=200)

    @field_validator("delta")
    @classmethod
    def _nonzero(cls, v: int) -> int:
        if v == 0:
            raise ValueError("调整数量不能为 0")
        return v

    @field_validator("note")
    @classmethod
    def _note(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("请填写调整备注")
        return v


class ShipIn(BaseModel):
    tracking_no: str | None = Field(default=None, max_length=64)
    # Cash goods orders (reported to WeChat): 1 快递 (needs both below) / 2 同城配送 / 4 用户自提.
    logistics_type: int | None = None
    express_company: str | None = Field(default=None, max_length=16)


class EventPatch(BaseModel):
    heat: int | None = None
    participant_count: int | None = Field(default=None, ge=0)
    like_count: int | None = Field(default=None, ge=0)
    voting_ends_at: datetime | None = None
    reward_text: str | None = Field(default=None, max_length=100)
    ai_allowed: bool | None = None
    ai_label: str | None = Field(default=None, max_length=40)
    track: str | None = Field(default=None, max_length=100)
    video_status: str | None = Field(default=None, max_length=40)
    cover_url: str | None = Field(default=None, max_length=500)
    featured: bool | None = None


# ---------- responses ----------


class UserOut(BaseModel):
    id: int
    nickname: str
    avatar_url: str | None
    city: str
    district: str
    community: str
    flower_balance: int
    growth_value: int
    level_name: str
    next_level_name: str | None
    next_level_value: int | None
    enrolled_count: int
    submission_count: int
    received_like_count: int
    flower_debt: int
    frozen: bool
    share_source: str | None = None
    invite_code: str | None = None
    created_at: datetime


class LoginOut(BaseModel):
    token: str
    signup_ticket: str | None = None
    user: UserOut


class AvatarOut(BaseModel):
    avatar_url: str


class CategoryOut(BaseModel):
    name: str
    note: str
    icon_key: str
    image_url: str | None
    event_count: int


class SummaryOut(BaseModel):
    event_count: int
    category_count: int
    geo_levels: int


class EventOut(BaseModel):
    subtitle: str = ""
    badge_url: str | None = None
    reward_product_id: int | None = None
    registration_ends_at: datetime | None = None
    id: int
    title: str
    category: str
    desc: str
    geo: str
    status_text: str
    emoji: str
    icon_key: str
    cover_url: str | None
    heat: int
    participant_count: int
    like_count: int
    flower_count: int  # legacy alias of like_count
    voting_ends_at: datetime | None  # no likes after this time; null = open
    reward_text: str
    ai_allowed: bool
    ai_label: str
    track: str
    video_status: str
    enrolled: bool
    is_regular: bool = False
    topic_tag: str = ""
    interactive_tag: str = ""
    share_template: str = ""


class EnrollOut(BaseModel):
    enrolled: bool
    first_time: bool
    bonus: int  # always 0: enrolling no longer pays flowers (kept for client compatibility)
    participant_count: int
    flower_balance: int


class AuthorOut(BaseModel):
    id: int
    nickname: str
    avatar_url: str | None
    city: str


class SubmissionOut(BaseModel):
    is_demo: bool = False
    cover_url: str | None = None
    entry_group: str
    share_count: int
    id: int
    event_id: int
    event_title: str
    title: str
    description: str
    submit_mode: str = "link"
    finder_nickname: str | None = None
    video_url: str = ""
    finder_user_name: str | None
    feed_id: str | None
    feed_token: str | None
    status: str
    reject_reason: str | None
    like_count: int
    flower_count: int  # legacy alias of like_count
    liked: bool = False
    rank: int | None = None
    author: AuthorOut
    created_at: datetime


class SubmissionDetail(SubmissionOut):
    share_template: str = ""
    event_available: bool
    voting_enabled: bool
    voting_disabled_reason: str | None = None
    voting_ends_at: datetime | None


class LikeOut(BaseModel):
    already_liked: bool
    like_count: int
    liker_bonus: int
    flower_balance: int


class LedgerEntryOut(BaseModel):
    id: int
    delta: int
    reason: str
    reason_text: str
    balance_after: int
    note: str | None = None
    created_at: datetime


class LedgerPage(BaseModel):
    balance: int
    debt: int
    items: list[LedgerEntryOut]
    total: int


class RankingOut(BaseModel):
    rank: int
    submission_id: int
    author_id: int
    title: str
    event_title: str
    author_nickname: str
    author_avatar_url: str | None
    city: str
    like_count: int
    flower_count: int  # legacy alias of like_count


class ProductOut(BaseModel):
    id: int
    name: str
    subtitle: str
    reward_desc: str
    category: str
    kind: str
    price: int
    image_url: str | None
    stock: int
    featured: bool
    cash_price: int
    max_deduct_cash: int
    storefront: bool
    list_price: int


class StoreProductOut(ProductOut):
    display_tag: str
    is_new: bool
    direct_supply: bool
    store_category: str


class QuoteIn(BaseModel):
    product_id: int
    use_flowers: bool = True


class QuoteOut(ConfirmedQuote):
    flower_balance: int
    buyer_shipping_cents: int | None = None
    pending_promoter: str | None = None


class ShopConfigOut(BaseModel):
    flower_rate: int
    cash_pay_enabled: bool


class OrderOut(BaseModel):
    after_sale: dict | None = None
    id: int
    product: ProductOut
    quantity: int
    total_price: int
    status: str
    status_text: str
    address: Address | None
    tracking_no: str | None
    created_at: datetime
    # Cash orders (cents); all 0 / None for flower-only orders.
    cash_total: int
    deduct_cash: int
    deduct_flowers: int
    pay_amount: int
    buyer_shipping_cents: int = 0
    actual_paid_cents: int | None = None
    refund_cents: int = 0
    has_finance: bool = False
    expire_at: datetime | None
    paid_at: datetime | None
    completed_at: datetime | None = None
    # The after-sale window falls back to it for older orders without completed_at.
    shipped_at: datetime | None = None


class PayParams(BaseModel):
    """Arguments for the mini program's wx.requestPayment; `mock` means show a fake pay dialog."""

    timeStamp: str
    nonceStr: str
    package: str
    signType: str
    paySign: str
    mock: bool


# ---------- admin ----------


class AdminUserOut(UserOut):
    openid: str
    frozen_reason: str | None


class EventAdminOut(EventOut):
    featured: bool
    sort_order: int


class PaymentOut(BaseModel):
    kind: str
    out_no: str
    amount: int
    status: str
    wx_id: str | None
    created_at: datetime
    # WeChat reported this refund successful after it was marked refunded offline.
    wechat_after_offline: bool = False


class OrderAdminOut(OrderOut):
    user_id: int
    user_nickname: str
    out_trade_no: str | None = None
    transaction_id: str | None = None
    payments: list[PaymentOut] = []
    # Server-computed operator actions on a `refunding` order's latest refund.
    refund_retryable: bool = False
    refund_offline_allowed: bool = False
    refund_mismatch: bool = False
    # 发货信息上报
    logistics_type: int | None = None
    express_company: str | None = None
    shipping_reported: bool = False
    shipping_report_error: str | None = None
    shipping_report_needed: bool = False


class ExpressCompanyOut(BaseModel):
    code: str
    name: str


class ProductAdminIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    subtitle: str = Field(default="", max_length=200)
    reward_desc: str = Field(default="", max_length=200)
    category: str = Field(default="", max_length=40)
    display_tag: str = Field(default="", max_length=16)
    is_new: bool = True
    direct_supply: bool = True
    kind: str = Field(default="goods", max_length=16)
    price: int = Field(default=0, ge=0)
    cash_price: int = Field(default=0, ge=0)
    max_deduct_cash: int = Field(default=0, ge=0)
    storefront: bool = False
    list_price: int = Field(default=0, ge=0)
    stock: int = Field(default=999, ge=0)
    featured: bool = False
    active: bool = True
    sort_order: int = 0
    image: str = Field(default="", max_length=500)
    cost_cents: int = Field(default=0, ge=0)
    buyer_shipping_cents: int = Field(default=0, ge=0, le=10000000)
    shipping_cost_cents: int = Field(default=0, ge=0)


class ProductAdminPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    subtitle: str | None = Field(default=None, max_length=200)
    reward_desc: str | None = Field(default=None, max_length=200)
    category: str | None = Field(default=None, max_length=40)
    display_tag: str | None = Field(default=None, max_length=16)
    is_new: bool | None = None
    direct_supply: bool | None = None
    kind: str | None = Field(default=None, max_length=16)
    price: int | None = Field(default=None, ge=0)
    cash_price: int | None = Field(default=None, ge=0)
    max_deduct_cash: int | None = Field(default=None, ge=0)
    storefront: bool | None = None
    list_price: int | None = Field(default=None, ge=0)
    stock: int | None = Field(default=None, ge=0)
    # The stock the operator saw when editing `stock`; a mismatch (orders moved it
    # meanwhile) refuses the edit. Without it `stock` is set outright.
    stock_was: int | None = Field(default=None, ge=0)
    featured: bool | None = None
    active: bool | None = None
    sort_order: int | None = None
    image: str | None = Field(default=None, max_length=500)
    cost_cents: int | None = Field(default=None, ge=0)
    buyer_shipping_cents: int | None = Field(default=None, ge=0, le=10000000)
    shipping_cost_cents: int | None = Field(default=None, ge=0)


class ProductAdminOut(StoreProductOut):
    active: bool
    sort_order: int
    image: str
    cost_cents: int = 0
    shipping_cost_cents: int = 0
    buyer_shipping_cents: int = 0


class SettingsOut(BaseModel):
    flower_rate: int


class SettingsIn(BaseModel):
    flower_rate: int


class StatsOut(BaseModel):
    pending_after_sales: int | None = None
    pending_submissions: int
    pending_shipments: int
    users_today: int
    flowers_today: int  # sum of today's positive ledger rows
    likes_today: int  # valid likes made today
    risk_pending: int  # works flagged for review
    refund_abnormal: int  # refunding orders whose latest refund failed, ended abnormal or is stuck


class AdminAccountOut(BaseModel):
    role: Role
    tabs: list[str]
    id: int
    username: str
    display_name: str
    is_active: bool
    locked: bool
    last_login_at: datetime | None
    created_at: datetime


class AdminLoginOut(BaseModel):
    token: str
    account: AdminAccountOut


class CheckinOut(BaseModel):
    bonus: int
    flower_balance: int
    # False while frozen: the day stays open for a check-in after unfreezing.
    recorded: bool = True


class TodaySummaryOut(BaseModel):
    checked_in: bool
    uploads_rewarded: int
    upload_limit: int
    liker_flowers: int
    liker_cap: int


class StreakSummaryOut(BaseModel):
    days: int
    cycle_day: int
    next_bonus: int  # reward for the next creation day (position days + 1)
    today_counted: bool  # True: today already has a creation day, so next_bonus is for tomorrow


class InviteSummaryOut(BaseModel):
    capped: int = 0
    skipped: int = 0
    pending: int
    rewarded: int


class FlowerSummaryOut(BaseModel):
    balance: int
    debt: int
    today: TodaySummaryOut
    streak: StreakSummaryOut
    invites: InviteSummaryOut


class InviteeOut(BaseModel):
    id: int
    nickname: str
    avatar_url: str | None


class InvitationOut(BaseModel):
    invitee: InviteeOut
    status: str
    created_at: datetime
    rewarded_at: datetime | None


class PublicFlowerRules(BaseModel):
    """FlowerRules without `risk`: the anti-cheat thresholds stay admin-only."""

    upload: UploadRules
    streak: StreakRules
    invite: InviteRules
    like: LikeRules
    share: ShareRules
    checkin: CheckinRules


class FlowerRulesOut(BaseModel):
    version: int
    rules: PublicFlowerRules


# ---------- admin: flower points ----------


def _required_text(v: str) -> str:
    v = v.strip()
    if not v:
        raise ValueError("不能为空")
    return v


class RefundOfflineIn(BaseModel):
    note: str = Field(max_length=200)

    _note = field_validator("note")(_required_text)


class RefundMismatchIn(RefundOfflineIn):
    amount: int = Field(strict=True, gt=0, le=2147483647)


class FlowerRulesIn(BaseModel):
    @field_validator("rules")
    @classmethod
    def invitation_policy(cls, rules):
        if (rules.invite.inviter, rules.invite.daily_limit, rules.invite.invitee_first) != (10, 3, 0):
            raise ValueError("V2 邀请规则为每人 10 朵，每日最多 3 人，无受邀额外奖励")
        return rules

    rules: FlowerRules
    note: str = Field(max_length=200)

    _note = field_validator("note")(_required_text)


class FlowerRuleVersionOut(BaseModel):
    version: int
    rules: FlowerRules
    note: str
    created_at: datetime
    created_by: int | None


class UserRefOut(BaseModel):
    id: int
    nickname: str


class AdminLikeOut(BaseModel):
    id: int
    user: UserRefOut
    sharer_id: int | None
    status: str
    invalid_reason: str | None
    created_at: datetime


# Reasons end up in ledger notes and `likes.invalid_reason` (varchar 200)
# behind a short prefix such as 「点赞作废：」, so cap them well below that.
REASON_MAX = 100


class InvalidateLikesIn(BaseModel):
    like_ids: list[int] | None = None
    user_id: int | None = None
    since: datetime | None = None
    until: datetime | None = None
    reason: str = Field(max_length=REASON_MAX)

    _reason = field_validator("reason")(_required_text)


class InvalidateLikesOut(BaseModel):
    invalidated: int
    clawed_back: int


class RestoreLikesIn(BaseModel):
    like_ids: list[int]
    reason: str = Field(max_length=REASON_MAX)

    _reason = field_validator("reason")(_required_text)


class RestoreLikesOut(BaseModel):
    restored: int


class RiskSubmissionOut(SubmissionOut):
    likes_last_hour: int


class FreezeIn(BaseModel):
    frozen: bool
    reason: str | None = Field(default=None, max_length=200)

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str | None) -> str | None:
        return (v or "").strip() or None


class WaiveDebtIn(BaseModel):
    note: str = Field(max_length=REASON_MAX)

    _note = field_validator("note")(_required_text)


class InvalidateInvitationIn(BaseModel):
    reason: str = Field(max_length=REASON_MAX)

    _reason = field_validator("reason")(_required_text)


class AdminInvitationOut(BaseModel):
    inviter: UserRefOut
    invitee: UserRefOut
    status: str
    first_submission_id: int | None
    created_at: datetime
    rewarded_at: datetime | None
