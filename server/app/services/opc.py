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

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from typing import Annotated

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import and_, func, or_, select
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
ATTRIBUTION_DURATION = timedelta(days=365)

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
        if exists is None:
            user.invite_code = code
            db.flush()
            return code
    raise RuntimeError("无法生成唯一邀请码")


def bind_user_attribution(
    db: Session,
    user_id: int,
    promoter_code: str,
    now: datetime | None = None,
) -> UserAttribution | None:
    """用户首次通过主理人/渠道专属码注册时锁定归属（12 个月一期）。

    已存在有效未过期归属时不覆盖（一单只归一人，看第一次）。
    """
    code = (promoter_code or "").strip()
    if not code:
        return None
    promoter = db.scalar(
        select(Promoter).where(Promoter.invite_code == code, Promoter.status == "ACTIVE")
    )
    if promoter is None:
        return None
    if promoter.user_id and promoter.user_id == user_id:
        return None

    ts = _aware(now or utcnow())
    existing = db.get(UserAttribution, user_id)
    if existing is not None:
        if _aware(existing.valid_until) >= ts:
            return existing
        # 已过期：允许重新绑定
        existing.owner_promoter_id = promoter.id
        existing.first_order_at = ts
        existing.valid_until = ts + ATTRIBUTION_DURATION
        existing.last_activity_at = ts
        db.flush()
        return existing

    attr = UserAttribution(
        user_id=user_id,
        owner_promoter_id=promoter.id,
        first_order_at=ts,
        valid_until=ts + ATTRIBUTION_DURATION,
        last_activity_at=ts,
    )
    db.add(attr)
    db.flush()
    return attr


def touch_attribution(db: Session, user_id: int, activity_time: datetime | None = None) -> None:
    """复购或产生服务记录（投稿通过/服务预约）时自动顺延归属 12 个月."""
    ts = _aware(activity_time or utcnow())
    attr = db.get(UserAttribution, user_id)
    if attr is None or _aware(attr.valid_until) < ts:
        return
    owner = db.get(Promoter, attr.owner_promoter_id)
    if owner is None or owner.status != "ACTIVE":
        return
    attr.valid_until = ts + ATTRIBUTION_DURATION
    attr.last_activity_at = ts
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


def _month_range_utc(stat_month: str) -> tuple[datetime, datetime]:
    year, month = map(int, stat_month.split("-"))
    start_bj = datetime(year, month, 1, tzinfo=BEIJING)
    if month == 12:
        end_bj = datetime(year + 1, 1, 1, tzinfo=BEIJING)
    else:
        end_bj = datetime(year, month + 1, 1, tzinfo=BEIJING)
    return start_bj.astimezone(UTC), end_bj.astimezone(UTC)


def get_effective_tier(db: Session, promoter_id: int, order_time: datetime) -> int:
    """本月订单统一按上月核定档位计算；新签约主理人首月默认一档."""
    pm = prev_month_str(order_time)
    row = db.get(MonthlyTier, (promoter_id, pm))
    return row.tier if row is not None else 1


def resolve_attribution(
    db: Session,
    user_id: int,
    order_time: datetime,
) -> tuple[str, Promoter | None, int | None]:
    """判定订单归属来源：返回 (mode, manager_promoter, channel_center_id).

    mode:
      - 'MANAGER': 有效活跃 OPC 主理人 -> 走档位分配
      - 'CHANNEL_SELF': 无归属/已过期/归属渠道自营 -> 渠道拿 55% 全额
      - 'HOLD': 主理人非 ACTIVE -> 暂挂该单，待状态恢复或人工处理
    """
    ts = _aware(order_time)
    attr = db.get(UserAttribution, user_id)
    if attr is None or _aware(attr.valid_until) < ts:
        return "CHANNEL_SELF", None, None

    owner = db.get(Promoter, attr.owner_promoter_id)
    if owner is None:
        return "CHANNEL_SELF", None, None

    if owner.status != "ACTIVE":
        if owner.type == "OPC_MANAGER":
            return "HOLD", owner, owner.channel_center_id
        return "CHANNEL_SELF", None, None

    # 活跃归属：复购自动顺延 12 个月
    attr.valid_until = ts + ATTRIBUTION_DURATION
    attr.last_activity_at = ts
    db.flush()

    if owner.type == "OPC_MANAGER":
        return "MANAGER", owner, owner.channel_center_id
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

    net_cents = compute_order_net_profit_cents(order)
    order.net_profit_cents = net_cents
    if net_cents <= 0:
        db.flush()
        return None

    policy = distribution(db)
    net_yuan = _q(Decimal(net_cents) / Decimal("100"))
    order_time = _aware(order.created_at or utcnow())
    mode, manager, channel_id = resolve_attribution(db, order.user_id, order_time)

    if mode == "HOLD" and manager is not None:
        tier = get_effective_tier(db, manager.id, order_time)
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
        tier = get_effective_tier(db, manager.id, order_time)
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
) -> CommissionLedger | None:
    """订单退款后按原路径逆向冲正分润流水（幂等）."""
    ledger = db.scalar(select(CommissionLedger).where(CommissionLedger.order_id == order.id))
    if ledger is None or ledger.status == "reversed":
        return ledger
    ledger.status = "reversed"
    ledger.reversed_at = utcnow()
    ledger.note = reason
    db.flush()
    return ledger


def promoter_month_gmv(db: Session, promoter_id: int, stat_month: str) -> Decimal:
    """统计主理人名下归属用户在指定自然月的有效消费成交总额（元）.

    只算下单时归属该主理人的订单：有分润流水的按流水上的 manager_id（下单时的归属，
    之后改绑不搬走）；净利润为 0 没有流水的，按当前归属的有效期
    [first_order_at, valid_until] 判断。绑定之前的订单不算。"""
    start_utc, end_utc = _month_range_utc(stat_month)
    total_cents = db.scalar(
        select(func.coalesce(func.sum(Order.pay_amount), 0))
        .outerjoin(CommissionLedger, CommissionLedger.order_id == Order.id)
        .outerjoin(UserAttribution, UserAttribution.user_id == Order.user_id)
        .where(
            or_(
                CommissionLedger.manager_id == promoter_id,
                and_(
                    CommissionLedger.id.is_(None),
                    UserAttribution.owner_promoter_id == promoter_id,
                    Order.created_at >= UserAttribution.first_order_at,
                    Order.created_at <= UserAttribution.valid_until,
                ),
            ),
            Order.cash_total > 0,
            Order.status.in_(("pending_shipment", "shipped", "completed")),
            Order.created_at >= start_utc,
            Order.created_at < end_utc,
        )
    ) or 0
    return _q(Decimal(int(total_cents)) / Decimal("100"))


def settle_monthly_tiers(db: Session, stat_month: str | None = None) -> list[MonthlyTier]:
    """每月 1 日 00:00 核定上月各 OPC 主理人归属用户 GMV 并写入 monthly_tiers，次月生效."""
    target_month = stat_month or prev_month_str(utcnow())
    managers = db.scalars(select(Promoter).where(Promoter.type == "OPC_MANAGER")).all()
    results: list[MonthlyTier] = []
    now = utcnow()
    snapshot_key = "opc-month:" + target_month
    snapshot = db.get(AppSetting, snapshot_key)
    if snapshot:
        rules = snapshot.value["content"]
    else:
        historical = db.scalar(select(MonthlyTier).where(MonthlyTier.stat_month == target_month).limit(1))
        policy = {"revision": 0, "content": DEFAULT_RULES} if historical else distribution(db)
        db.add(AppSetting(key=snapshot_key, value=policy))
        rules = policy["content"]
    for mgr in managers:
        row = db.get(MonthlyTier, (mgr.id, target_month))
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
