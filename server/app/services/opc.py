"""OPC 主理人分润模型引擎（严格遵循《技术规格 v1.0》）.

核心不变量：
1. 净利润三分法守恒：platform + risk + pool == N
2. 渠道端守恒：manager + channel == pool
3. 三方比例合计 100%，默认平台 40%、风险 5%、渠道池 55%
4. 档位表自洽：每档 manager_rate + channel_rate 等于该版本渠道池比例
5. 单订单唯一计提：commission_ledgers.order_id 唯一
6. 档位区间左闭右开、连续无空洞，默认[0,5w), [5w,15w), [15w,30w), [30w,50w), [50w,+∞)
7. 非负：N > 0 才产生分润流水；N <= 0 全为 0 且不产生流水
8. 合规约束：计酬公式无人数字段，推荐人/拉人无奖励；仅「主理人—终端消费者」单层归属。
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from typing import Annotated

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import and_, case, func, or_, select, text, true
from sqlalchemy.orm import Session

from app.models import (
    AppSetting,
    CommissionLedger,
    MonthlyTier,
    Order,
    Promoter,
    User,
    UserAttribution,
    utcnow,
)

BEIJING = timezone(timedelta(hours=8))

PLATFORM_RATE = Decimal("0.40")
RISK_POOL_RATE = Decimal("0.05")
CHANNEL_POOL_RATE = Decimal("0.55")
assert PLATFORM_RATE + RISK_POOL_RATE + CHANNEL_POOL_RATE == Decimal("1.00")

TWOPLACES = Decimal("0.01")


def anniversary(ts):
    local = _aware(ts).astimezone(BEIJING)
    try:
        return local.replace(year=local.year + 1).astimezone(UTC)
    except ValueError:  # 29 February
        return local.replace(year=local.year + 1, day=28).astimezone(UTC)


TIER_TABLE: dict[int, dict[str, Decimal | str]] = {
    1: {"label": "一档", "min_gmv": Decimal("0"), "manager_rate": Decimal("0.30"), "channel_rate": Decimal("0.25")},
    2: {"label": "二档", "min_gmv": Decimal("50000"), "manager_rate": Decimal("0.35"), "channel_rate": Decimal("0.20")},
    3: {"label": "三档", "min_gmv": Decimal("150000"), "manager_rate": Decimal("0.40"), "channel_rate": Decimal("0.15")},
    4: {"label": "四档", "min_gmv": Decimal("300000"), "manager_rate": Decimal("0.45"), "channel_rate": Decimal("0.10")},
    5: {"label": "五档", "min_gmv": Decimal("500000"), "manager_rate": Decimal("0.47"), "channel_rate": Decimal("0.08")},
}

for _tier, _cfg in TIER_TABLE.items():
    assert _cfg["manager_rate"] + _cfg["channel_rate"] == CHANNEL_POOL_RATE


@dataclass(frozen=True)
class CommissionBreakdown:
    net_profit: Decimal
    platform_amt: Decimal
    risk_amt: Decimal
    pool_amt: Decimal
    manager_amt: Decimal
    channel_amt: Decimal
    source_type: str
    tier_snapshot: int | None


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _q(val: Decimal) -> Decimal:
    return val.quantize(TWOPLACES, rounding=ROUND_HALF_UP)


Percent = Annotated[int, Field(strict=True, ge=0, le=100)]


class TierRule(BaseModel):
    min_gmv: int = Field(strict=True, ge=0, le=10**12)
    manager: Percent
    channel: Percent


class Distribution(BaseModel):
    platform: Percent
    risk: Percent
    pool: Percent
    tiers: list[TierRule] = Field(min_length=5, max_length=5)

    @model_validator(mode="after")
    def check_rates(self):
        if self.platform + self.risk + self.pool != 100:
            raise ValueError("平台、风险和渠道池比例之和必须为 100%")
        previous = -1
        for i, tier in enumerate(self.tiers):
            if tier.min_gmv <= previous or (i == 0 and tier.min_gmv != 0):
                raise ValueError("首档门槛应为 0，其余门槛须逐档增加")
            if tier.manager + tier.channel != self.pool:
                raise ValueError(f"第 {i+1} 档主理人和渠道比例之和必须等于渠道池")
            previous = tier.min_gmv
        return self


DEFAULT_RULES = dict(platform=int(PLATFORM_RATE*100), risk=int(RISK_POOL_RATE*100),
                     pool=int(CHANNEL_POOL_RATE*100), tiers=[
    dict(min_gmv=int(t["min_gmv"]), manager=int(t["manager_rate"]*100), channel=int(t["channel_rate"]*100))
    for t in TIER_TABLE.values()
])


def distribution(db):
    row = db.get(AppSetting, "content:distribution")
    return row.value if row else {"revision": 0, "content": DEFAULT_RULES}


def tier_table(rules):
    return {i: dict(label=TIER_TABLE[i]["label"], min_gmv=t["min_gmv"],
                    manager_rate=Decimal(t["manager"]).scaleb(-2), channel_rate=Decimal(t["channel"]).scaleb(-2))
            for i, t in enumerate(rules["tiers"], 1)}


def resolve_tier(attributed_gmv_month: Decimal | int | float, rules=None) -> int:
    gmv = Decimal(str(attributed_gmv_month))
    return max((i for i,t in enumerate((rules or DEFAULT_RULES)["tiers"], 1) if gmv >= t["min_gmv"]), default=1)


def calc_commission(
    net_profit: Decimal | int | float,
    source_type: str,
    tier: int | None = None,
    rules=None,
) -> CommissionBreakdown:
    """核心分润计算（纯 Decimal，严格断言 7 条不变量）."""
    if source_type not in ("MANAGER", "CHANNEL_SELF"):
        raise ValueError(f"Unsupported source_type: {source_type}")

    n = _q(Decimal(str(net_profit)))
    if n <= Decimal("0.00"):
        zero = Decimal("0.00")
        return CommissionBreakdown(
            net_profit=zero,
            platform_amt=zero,
            risk_amt=zero,
            pool_amt=zero,
            manager_amt=zero,
            channel_amt=zero,
            source_type=source_type,
            tier_snapshot=tier if source_type == "MANAGER" else None,
        )

    rates = rules or DEFAULT_RULES
    platform = _q(n * rates["platform"] / 100)
    risk = min(n - platform, _q(n * rates["risk"] / 100))
    # 尾差归入渠道池（保证三分法绝对守恒 platform + risk + pool == N）
    pool = n - platform - risk

    if source_type == "MANAGER":
        if tier not in TIER_TABLE:
            raise ValueError(f"Invalid tier for MANAGER: {tier}")
        mgr_rate = tier_table(rates)[tier]["manager_rate"]
        manager = min(pool, _q(n * mgr_rate))
        # 渠道额用 pool - manager 反算余额，杜绝浮点/舍入漂移
        channel = pool - manager
        tier_snap = tier
    else:
        manager = Decimal("0.00")
        channel = pool
        tier_snap = None

    # 落库前不变量断言（第 7 节）
    assert platform + risk + pool == n, f"三分法不守恒: {platform}+{risk}+{pool} != {n}"
    assert manager + channel == pool, f"渠道端不守恒: {manager}+{channel} != {pool}"
    assert platform >= 0 and risk >= 0 and pool >= 0 and manager >= 0 and channel >= 0, "分润金额不可为负"

    return CommissionBreakdown(
        net_profit=n,
        platform_amt=platform,
        risk_amt=risk,
        pool_amt=pool,
        manager_amt=manager,
        channel_amt=channel,
        source_type=source_type,
        tier_snapshot=tier_snap,
    )


def generate_promoter_code(prefix: str = "OPC") -> str:
    return f"{prefix}{secrets.token_hex(4).upper()}"


def generate_user_invite_code(user_id: int) -> str:
    # Deterministic-looking unique short code
    return f"LH{user_id:04d}{secrets.token_hex(2).upper()}"


def ensure_user_invite_code(db: Session, user: User) -> str:
    if user.invite_code:
        return user.invite_code
    for _ in range(10):
        code = generate_user_invite_code(user.id)
        exists = db.scalar(select(User.id).where(User.invite_code == code))
        if exists is None and not db.scalar(select(Promoter.id).where(Promoter.invite_code == code)):
            user.invite_code = code
            db.flush()
            return code
    raise RuntimeError("无法生成唯一邀请码")


def _beneficiary_user_ids(db: Session, promoter: Promoter) -> set[int]:
    """绑定此码后会从订单中分润的会员：主理人本人，及其所属渠道中心的会员。"""
    ids = {promoter.user_id} if promoter.user_id else set()
    if promoter.type == "OPC_MANAGER" and promoter.channel_center_id:
        center = db.get(Promoter, promoter.channel_center_id)
        if center is not None and center.user_id:
            ids.add(center.user_id)
    return ids


def clear_self_attributions(db: Session, promoter: Promoter, user_id: int) -> None:
    """运营给推广者关联会员时，清掉该会员此前绑到这个推广者（或它名下主理人）的归属，
    免得关联后变成自购分润（计提时另有自购校验兜底）。"""
    from app.models import PromotionSource
    pending = db.get(PromotionSource, user_id)
    if pending:
        candidate = db.get(Promoter, pending.promoter_id)
        if candidate and (candidate.id == promoter.id or (
                promoter.type == "CHANNEL_CENTER" and candidate.channel_center_id == promoter.id)):
            db.delete(pending)
            db.flush()
    attr = db.get(UserAttribution, user_id)
    if attr is None:
        return
    owner = db.get(Promoter, attr.owner_promoter_id)
    if owner is not None and (owner.id == promoter.id or (
        promoter.type == "CHANNEL_CENTER" and owner.channel_center_id == promoter.id
    )):
        db.delete(attr)
        db.flush()


def bind_user_attribution(
    db: Session,
    user_id: int,
    promoter_code: str,
    now: datetime | None = None,
) -> UserAttribution | None:
    """首笔现金订单支付成功时锁定归属（12 个月一期）。

    已存在有效未过期归属时不覆盖（一单只归一人，看第一次），原样返回已有归属，调用方
    比对 owner_promoter_id 判断是否绑到了这次的码。first_order_at 记的是绑定时间。
    """
    code = (promoter_code or "").strip()
    if not code:
        return None
    promoter = db.scalar(
        select(Promoter).where(Promoter.invite_code == code, Promoter.status == "ACTIVE")
    )
    if promoter is None:
        return None
    # 不能绑定自己的码，也不能绑定自己渠道中心名下主理人的码（自购不计酬）
    if user_id in _beneficiary_user_ids(db, promoter):
        return None

    from app.services.common import insert_ignore

    ts = _aware(now or utcnow())
    # 同一用户并发绑定（两台设备、重放请求）：插入冲突时不报错，落到下面按已有归属处理
    inserted = db.execute(
        insert_ignore(db, UserAttribution).values(
            user_id=user_id, owner_promoter_id=promoter.id, first_order_at=ts,
            valid_until=anniversary(ts), last_activity_at=ts,
        ).on_conflict_do_nothing(index_elements=["user_id"]).returning(UserAttribution.user_id)
    ).scalar_one_or_none()
    existing = db.scalars(
        select(UserAttribution).where(UserAttribution.user_id == user_id)
        .with_for_update().execution_options(populate_existing=True)
    ).one()
    if inserted is not None or _aware(existing.valid_until) >= ts:
        return existing
    # 已过期：允许重新绑定
    existing.owner_promoter_id = promoter.id
    existing.first_order_at = ts
    existing.valid_until = anniversary(ts)
    existing.last_activity_at = ts
    db.flush()
    return existing


def touch_attribution(db: Session, user_id: int, activity_time: datetime | None = None) -> None:
    """复购或产生服务记录（投稿通过/服务预约）时自动顺延归属 12 个月."""
    ts = _aware(activity_time or utcnow())
    attr = db.get(UserAttribution, user_id)
    if attr is None or _aware(attr.valid_until) < ts:
        return
    owner = db.get(Promoter, attr.owner_promoter_id)
    if owner is None or owner.status != "ACTIVE":
        return
    attr.valid_until = max(_aware(attr.valid_until), anniversary(ts))
    attr.last_activity_at = max(_aware(attr.last_activity_at), ts)
    db.flush()


def prev_month_str(dt: datetime) -> str:
    local = _aware(dt).astimezone(BEIJING)
    year, month = local.year, local.month
    if month == 1:
        return f"{year - 1:04d}-12"
    return f"{year:04d}-{month - 1:02d}"


def month_str(dt: datetime) -> str:
    local = _aware(dt).astimezone(BEIJING)
    return f"{local.year:04d}-{local.month:02d}"


def check_stat_month(value: str, now: datetime | None = None) -> str:
    """校验结算月份：格式 YYYY-MM（01–12），且须是已结束的月份（北京时间）。"""
    if not isinstance(value, str) or re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value) is None:
        raise ValueError(f"月份格式应为 YYYY-MM（01–12），收到 {value!r}")
    if value >= month_str(now or utcnow()):
        raise ValueError(f"{value} 尚未结束，只能核定已结束的月份")
    return value


def _month_range_utc(stat_month: str) -> tuple[datetime, datetime]:
    year, month = map(int, stat_month.split("-"))
    start_bj = datetime(year, month, 1, tzinfo=BEIJING)
    if month == 12:
        end_bj = datetime(year + 1, 1, 1, tzinfo=BEIJING)
    else:
        end_bj = datetime(year, month + 1, 1, tzinfo=BEIJING)
    return start_bj.astimezone(UTC), end_bj.astimezone(UTC)


# pg_advisory_xact_lock key serializing monthly-tier settlement (timer, console button and the
# lazy settlement in record_order_commission). Arbitrary constant, unique in this codebase.
SETTLE_LOCK_KEY = 0x4F50_4353  # "OPCS"


def _lock_settlement(db: Session) -> None:
    """Transaction-level lock so overlapping settle runs take turns (no-op on SQLite, which
    serializes writers anyway). Lock order: taken after any order row lock, and settlement
    itself locks no rows, so it cannot deadlock with the order paths."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": SETTLE_LOCK_KEY})


def get_effective_tier(db: Session, promoter_id: int, order_time: datetime, *, settle: bool = False) -> int:
    """本月订单统一按上月核定档位计算；新签约主理人首月默认一档.

    settle=True（计提分润时）：上月已结束却还没有核定记录（定时任务尚未跑到 / 跑失败），
    先在当前事务里补核定该主理人的上月档位再取，免得按一档计提后永久定格。核定后仍
    没有记录（不是主理人）才按一档。只读展示不传 settle，不写库。"""
    pm = prev_month_str(order_time)
    row = db.get(MonthlyTier, (promoter_id, pm))
    if row is None and settle and pm < month_str(utcnow()):
        settle_monthly_tiers(db, pm, promoter_ids=[promoter_id])
        row = db.get(MonthlyTier, (promoter_id, pm))
    return row.tier if row is not None else 1


def _manager_channel_id(db: Session, manager: Promoter, buyer_id: int) -> int | None:
    """主理人订单中渠道份额归谁：所属渠道中心 ACTIVE 且买家不是渠道中心本人时归渠道中心，
    否则为 None（平台待分配）。"""
    if not manager.channel_center_id:
        return None
    center = db.get(Promoter, manager.channel_center_id)
    if center is None or center.status != "ACTIVE" or (center.user_id and center.user_id == buyer_id):
        return None
    return center.id


def resolve_attribution(
    db: Session,
    user_id: int,
    order_time: datetime,
    snapshot_order: Order | None = None,
) -> tuple[str, Promoter | None, int | None]:
    """判定订单归属来源：返回 (mode, manager_promoter, channel_center_id).

    mode:
      - 'MANAGER': 有效活跃 OPC 主理人 -> 走档位分配
      - 'CHANNEL_SELF': 无归属/已过期/下单早于绑定/归属渠道自营/主理人自购 -> 渠道拿 55% 全额
      - 'HOLD': 主理人非 ACTIVE -> 暂挂该单，待状态恢复或人工处理

    自购不计酬：买家是主理人本人 -> CHANNEL_SELF、渠道为 None（平台待分配）；买家是渠道
    中心本人 -> 渠道份额为 None（平台待分配）。渠道中心非 ACTIVE 时同样为 None。
    """
    ts = _aware(order_time)
    attr = db.get(UserAttribution, user_id)
    # 归属须覆盖下单时刻：绑定（first_order_at）之前下的单不算，过期之后的也不算
    if snapshot_order is not None and snapshot_order.source_captured_at is not None:
        if not snapshot_order.source_promoter_id or not attr or attr.owner_promoter_id != snapshot_order.source_promoter_id:
            return "NATURAL", None, None
    elif attr is None or _aware(attr.first_order_at) > ts or _aware(attr.valid_until) < ts:
        return "CHANNEL_SELF", None, None

    owner = db.get(Promoter, attr.owner_promoter_id)
    if owner is None or (owner.user_id and owner.user_id == user_id):
        return "CHANNEL_SELF", None, None

    if owner.status != "ACTIVE":
        if owner.type == "OPC_MANAGER":
            return "HOLD", owner, _manager_channel_id(db, owner, user_id)
        return "CHANNEL_SELF", None, None

    # 活跃归属：复购自动顺延 12 个月
    attr.valid_until = max(_aware(attr.valid_until), anniversary(ts))
    attr.last_activity_at = max(_aware(attr.last_activity_at), ts)
    db.flush()

    if owner.type == "OPC_MANAGER":
        return "MANAGER", owner, _manager_channel_id(db, owner, user_id)
    return "CHANNEL_SELF", None, owner.id


def compute_order_net_profit_cents(order: Order) -> int:
    """净利润 N = 实收 - 商品采购成本 - 平台承担仓储物流费（单位分，下限为 0）."""
    if not order.is_cash or order.pay_amount <= 0:
        return 0
    product = order.product
    cost = (product.cost_cents or 0) * order.quantity if product else 0
    shipping = (product.shipping_cost_cents or 0) if product else 0
    return max(0, order.pay_amount - cost - shipping)


def record_order_commission(db: Session, order: Order) -> CommissionLedger | None:
    """现金订单支付成功时计提 OPC 分润（幂等，单订单唯一一条流水）."""
    if not order.is_cash:
        return None
    existing = db.scalar(select(CommissionLedger).where(CommissionLedger.order_id == order.id))
    if existing is not None:
        return existing

    from app.models import OrderFinance
    from app.services.settlements import refresh
    finance = db.get(OrderFinance, order.id)
    if finance:
        return refresh(db, order, finance)

    net_cents = compute_order_net_profit_cents(order)
    order.net_profit_cents = net_cents
    if net_cents <= 0:
        db.flush()
        return None

    policy = distribution(db)
    net_yuan = _q(Decimal(net_cents) / Decimal("100"))
    order_time = _aware(order.created_at or utcnow())
    mode, manager, channel_id = resolve_attribution(db, order.user_id, order_time, order)
    if mode == "NATURAL":
        db.flush()
        return None
    # 档位按支付所在月的上月核定结果（与 promoter_month_gmv 按支付时间计入月份一致）
    tier_time = _aware(order.paid_at or order_time)

    if mode == "HOLD" and manager is not None:
        tier = get_effective_tier(db, manager.id, tier_time, settle=True)
        bd = calc_commission(net_yuan, "MANAGER", tier, policy["content"])
        ledger = CommissionLedger(
            order_id=order.id,
            net_profit=bd.net_profit,
            source_type="MANAGER",
            tier_snapshot=bd.tier_snapshot,
            manager_id=manager.id,
            channel_id=channel_id,
            channel_account_label="" if channel_id else "平台待分配",
            platform_amt=bd.platform_amt,
            risk_amt=bd.risk_amt,
            manager_amt=bd.manager_amt,
            channel_amt=bd.channel_amt,
            status="pending_hold",
            note="主理人状态非 ACTIVE，暂挂待处理",
        )
    elif mode == "MANAGER" and manager is not None:
        tier = get_effective_tier(db, manager.id, tier_time, settle=True)
        bd = calc_commission(net_yuan, "MANAGER", tier, policy["content"])
        ledger = CommissionLedger(
            order_id=order.id,
            net_profit=bd.net_profit,
            source_type="MANAGER",
            tier_snapshot=bd.tier_snapshot,
            manager_id=manager.id,
            channel_id=channel_id,
            channel_account_label="" if channel_id else "平台待分配",
            platform_amt=bd.platform_amt,
            risk_amt=bd.risk_amt,
            manager_amt=bd.manager_amt,
            channel_amt=bd.channel_amt,
            status="settled",
        )
    else:
        bd = calc_commission(net_yuan, "CHANNEL_SELF", None, policy["content"])
        ledger = CommissionLedger(
            order_id=order.id,
            net_profit=bd.net_profit,
            source_type="CHANNEL_SELF",
            tier_snapshot=None,
            manager_id=None,
            channel_id=channel_id,
            channel_account_label="" if channel_id else "平台待分配",
            platform_amt=bd.platform_amt,
            risk_amt=bd.risk_amt,
            manager_amt=bd.manager_amt,
            channel_amt=bd.channel_amt,
            status="settled",
        )

    db.add(AppSetting(key=f"opc-order:{order.id}", value=policy["revision"]))
    db.add(ledger)
    db.flush()
    return ledger


def reverse_order_commission(
    db: Session,
    order: Order,
    reason: str = "订单退款按原路径逆向冲正",
    *, refund_amount: int | None = None,
) -> CommissionLedger | None:
    """订单退款后按原路径逆向冲正分润流水（幂等）.

    调用方持有订单行锁；流水行同样加锁（锁序：订单 → 流水，与人工释放暂挂流水一致），
    免得与并发的人工释放互相覆盖。"""
    from app.models import OrderFinance
    from app.services.settlements import record_full_refund
    finance = db.get(OrderFinance, order.id)
    if finance:
        record_full_refund(db, order, finance, reason, refund_amount)
        return db.scalar(select(CommissionLedger).where(CommissionLedger.order_id == order.id))
    ledger = db.scalars(
        select(CommissionLedger).where(CommissionLedger.order_id == order.id)
        .with_for_update().execution_options(populate_existing=True)
    ).one_or_none()
    if ledger is None or ledger.status == "reversed":
        return ledger
    ledger.status = "reversed"
    ledger.reversed_at = utcnow()
    ledger.note = reason
    db.flush()
    return ledger


def promoter_month_gmv(db: Session, promoter_id: int, stat_month: str) -> Decimal:
    """统计主理人名下归属用户在指定自然月的有效消费成交总额（元）.

    按支付时间（paid_at，北京时间自然月）计入月份：月末下单、次月初支付的订单算次月，
    月初核定时上月的已付订单都已到齐，不会因核定时尚未支付而永久漏算。
    只算下单时归属该主理人的订单：有分润流水的按流水上的 manager_id（下单时的归属，
    之后改绑不搬走）；净利润为 0 没有流水的，按 resolve_attribution 的同一规则：当前归属
    的有效期 [first_order_at（绑定时间）, valid_until] 覆盖下单时间，且买家不是主理人本人。
    绑定之前的订单、主理人自购都不算。"""
    start_utc, end_utc = _month_range_utc(stat_month)
    promoter = db.get(Promoter, promoter_id)
    own_user_id = promoter.user_id if promoter is not None else None
    # 已付订单都有 paid_at（mark_paid 写入）；缺失时退回下单时间，仅为容错
    paid_time = func.coalesce(Order.paid_at, Order.created_at)
    from app.models import OrderFinance
    # A refund can include freight. Cap each order independently, not the monthly total.
    goods = (Order.pay_amount - func.coalesce(OrderFinance.refunded, 0)
             - func.coalesce(OrderFinance.basis["freight"].as_integer(), 0))
    total_cents = db.scalar(
        select(func.coalesce(func.sum(case((goods > 0, goods), else_=0)), 0))
        .select_from(Order)
        .outerjoin(OrderFinance, OrderFinance.order_id == Order.id)
        .outerjoin(CommissionLedger, CommissionLedger.order_id == Order.id)
        .outerjoin(UserAttribution, UserAttribution.user_id == Order.user_id)
        .where(
            or_(
                CommissionLedger.manager_id == promoter_id,
                and_(
                    CommissionLedger.id.is_(None),
                    Order.source_promoter_id == promoter_id,
                ),
                and_(
                    CommissionLedger.id.is_(None),
                    Order.source_captured_at.is_(None),
                    UserAttribution.owner_promoter_id == promoter_id,
                    Order.created_at >= UserAttribution.first_order_at,
                    Order.created_at <= UserAttribution.valid_until,
                    Order.user_id != own_user_id if own_user_id else true(),
                ),
            ),
            Order.cash_total > 0,
            Order.status.in_(("pending_shipment", "shipped", "completed")),
            paid_time >= start_utc,
            paid_time < end_utc,
        )
    ) or 0
    return _q(Decimal(int(total_cents)) / Decimal("100"))


def settle_monthly_tiers(
    db: Session, stat_month: str | None = None, *, promoter_ids: list[int] | None = None
) -> list[MonthlyTier]:
    """每月 1 日 00:00 核定上月各 OPC 主理人归属用户 GMV 并写入 monthly_tiers，次月生效.

    只能核定已结束的月份（核定结果永久保存，月中核定会把半个月的成交额定死），
    月份不合法或未结束时抛 ValueError。promoter_ids 只核定这些主理人（计提时的补核定）。

    定时任务、运营后台按钮和计提时的补核定可能同时运行：先取事务级咨询锁再读已有记录，
    后到者等前者提交后看到已核定的记录，原样跳过，不会撞主键。"""
    target_month = check_stat_month(stat_month) if stat_month is not None else prev_month_str(utcnow())
    _lock_settlement(db)
    stmt = select(Promoter).where(Promoter.type == "OPC_MANAGER")
    if promoter_ids is not None:
        stmt = stmt.where(Promoter.id.in_(promoter_ids))
    managers = db.scalars(stmt).all()
    results: list[MonthlyTier] = []
    now = utcnow()
    snapshot_key = "opc-month:" + target_month
    snapshot = db.get(AppSetting, snapshot_key, populate_existing=True)
    if snapshot:
        rules = snapshot.value["content"]
    else:
        historical = db.scalar(select(MonthlyTier).where(MonthlyTier.stat_month == target_month).limit(1))
        policy = {"revision": 0, "content": DEFAULT_RULES} if historical else distribution(db)
        db.add(AppSetting(key=snapshot_key, value=policy))
        rules = policy["content"]
    for mgr in managers:
        row = db.get(MonthlyTier, (mgr.id, target_month), populate_existing=True)
        if row is None:
            gmv = promoter_month_gmv(db, mgr.id, target_month)
            row = MonthlyTier(
                promoter_id=mgr.id,
                stat_month=target_month,
                attributed_gmv=gmv,
                tier=resolve_tier(gmv, rules),
                confirmed_at=now,
            )
            db.add(row)
        results.append(row)
    db.flush()
    return results
