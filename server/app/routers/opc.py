"""OPC 主理人 / 渠道服务中心 接口（小程序端 + 运营后台端）."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy.orm import Session

from app.deps import CurrentAdmin, CurrentUser, DB
from app.errors import bad_request, not_found
from app.models import AppSetting, CommissionBill, CommissionLedger, MonthlyTier, Promoter, User, UserAttribution, utcnow
from app.models import CommissionPosting
from app.routers import opc_applications, promotion, settlements
from app.services.promotion import resolve_entries, capture_first, ticket, share_source
from app.schemas import PromotionEntry
from app.services.invitations import finish_signup_invitation
from app.services.orders import lock_order
from app.services.opc import (
    BEIJING,
    distribution, tier_table as build_tiers,
    _aware,
    clear_self_attributions,
    generate_promoter_code,
    get_effective_tier,
    month_str,
    promoter_month_gmv,
    resolve_tier,
    settle_monthly_tiers,
)

router = APIRouter(tags=["opc"])
router.include_router(opc_applications.router)
router.include_router(promotion.router)
router.include_router(settlements.router)


class PromoterCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    type: Literal["OPC_MANAGER", "CHANNEL_CENTER"]
    user_id: int | None = None
    channel_center_id: int | None = None
    invite_code: str | None = Field(default=None, max_length=32)


class PromoterUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    status: Literal["ACTIVE", "INACTIVE"] | None = None
    channel_center_id: int | None = None
    user_id: int | None = None


class BindPromoterIn(BaseModel):
    signup_ticket: str | None = Field(default=None, max_length=512)
    personal_from: int | None = Field(default=None, gt=0, le=2147483647)
    entries: list[PromotionEntry] = Field(default_factory=list, max_length=16)
    invite_code: str | None = Field(default=None, min_length=1, max_length=32)
    source: str | None = Field(default=None, max_length=32)


class SettleMonthIn(BaseModel):
    # 格式和「须是已结束的月份」由 settle_monthly_tiers（check_stat_month）校验，错误返回 400
    stat_month: str | None = Field(default=None, max_length=16)


def _visible_ledger(p):
    field = CommissionLedger.manager_id if p.type == "OPC_MANAGER" else CommissionLedger.channel_id
    bill_id = (CommissionPosting.manager_bill_id if p.type == "OPC_MANAGER"
               else CommissionPosting.channel_bill_id)
    # Posted sales belong to the original payee. Only unposted and legacy
    # ledgers use the assignment time as a visibility boundary.
    first = (select(bill_id).where(CommissionPosting.order_id == CommissionLedger.order_id)
             .order_by(CommissionPosting.period).limit(1).correlate(CommissionLedger).scalar_subquery())
    owned = select(CommissionBill.id).where(CommissionBill.owner_user_id == p.user_id,
                                            CommissionBill.promoter_id == p.id)
    fallback = first.is_(None)
    if p.owner_since:
        fallback = and_(fallback, CommissionLedger.created_at >= p.owner_since)
    return and_(field == p.id, or_(fallback, first.in_(owned)))


def _promoter_dict(db: Session, p: Promoter, *, member=False) -> dict:
    cur_month = month_str(utcnow())
    now = utcnow()
    eff_tier = get_effective_tier(db, p.id, now) if p.type == "OPC_MANAGER" else None
    cur_gmv = promoter_month_gmv(db, p.id, cur_month) if p.type == "OPC_MANAGER" else Decimal("0.00")
    attr_count = db.scalar(
        select(func.count(UserAttribution.user_id)).where(UserAttribution.owner_promoter_id == p.id, UserAttribution.valid_until >= now)
    ) or 0

    if p.type == "OPC_MANAGER":
        settled_sum = db.scalar(
            select(func.coalesce(func.sum(CommissionLedger.manager_amt), 0)).where(
                _visible_ledger(p) if member else CommissionLedger.manager_id == p.id,
                CommissionLedger.status == "settled"
            )
        ) or Decimal("0.00")
    else:
        settled_sum = db.scalar(
            select(func.coalesce(func.sum(CommissionLedger.channel_amt), 0)).where(
                _visible_ledger(p) if member else CommissionLedger.channel_id == p.id,
                CommissionLedger.status == "settled"
            )
        ) or Decimal("0.00")

    rules = distribution(db)["content"]
    tier_info = build_tiers(rules).get(eff_tier) if eff_tier else None
    channel_name = None
    if p.channel_center_id:
        ch = db.get(Promoter, p.channel_center_id)
        channel_name = ch.name if ch else None

    return {
        "id": p.id,
        "user_id": p.user_id,
        "name": p.name,
        "type": p.type,
        "status": p.status,
        "invite_code": p.invite_code,
        "channel_center_id": p.channel_center_id,
        "channel_center_name": channel_name,
        "effective_tier": eff_tier,
        "effective_tier_label": tier_info["label"] if tier_info else None,
        "manager_rate": str(tier_info["manager_rate"]) if tier_info else None,
        "channel_rate": str(tier_info["channel_rate"]) if tier_info else (str(Decimal(rules["pool"]).scaleb(-2)) if p.type == "CHANNEL_CENTER" else None),
        "current_month": cur_month,
        "current_month_gmv": f"{cur_gmv:.2f}",
        "projected_next_tier": resolve_tier(cur_gmv, rules) if p.type == "OPC_MANAGER" else None,
        "attributed_users": int(attr_count),
        "pending_users": promotion.pending_count(db, p.id),
        "promotion_source": ticket(p.id) if p.status == "ACTIVE" else None,
        "settled_commission": f"{Decimal(str(settled_sum)):.2f}",
        "created_at": p.created_at.isoformat() if p.created_at else None,
    }


def _ledger_list(db, rows):
    keys = [f"opc-order:{row.order_id}" for row in rows]
    versions = dict(db.execute(select(AppSetting.key, AppSetting.value).where(AppSetting.key.in_(keys))).all())
    from app.models import OrderFinance
    from app.services.settlements import state
    from app.models import Order
    pairs = db.execute(select(OrderFinance, Order).join(Order, Order.id == OrderFinance.order_id)
                       .where(OrderFinance.order_id.in_([r.order_id for r in rows]))).all()
    now = utcnow()
    states = {f.order_id: state(db, order, f, now) for f, order in pairs}
    return [dict(_ledger_dict(row), revision=versions.get(key, 0),
                 status=states.get(row.order_id, row.status), monthly=row.order_id in states)
            for key, row in zip(keys, rows)]


def _ledger_dict(row: CommissionLedger) -> dict:
    return {
        "id": row.id,
        "order_id": row.order_id,
        "net_profit": f"{Decimal(str(row.net_profit)):.2f}",
        "source_type": row.source_type,
        "tier_snapshot": row.tier_snapshot,
        "manager_id": row.manager_id,
        "channel_id": row.channel_id,
        "channel_account_label": row.channel_account_label,
        "platform_amt": f"{Decimal(str(row.platform_amt)):.2f}",
        "risk_amt": f"{Decimal(str(row.risk_amt)):.2f}",
        "manager_amt": f"{Decimal(str(row.manager_amt)):.2f}",
        "channel_amt": f"{Decimal(str(row.channel_amt)):.2f}",
        "status": row.status,
        "reversed_at": row.reversed_at.isoformat() if row.reversed_at else None,
        "note": row.note,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


# ── Mini-program user endpoints ───────────────────────────────────────────────

@router.get("/me/opc")
def my_opc_dashboard(user: CurrentUser, db: DB) -> dict:
    """小程序端「OPC主理人 / 渠道服务商」入口数据."""
    promoters = db.scalars(
        select(Promoter).where(Promoter.user_id == user.id).order_by(Promoter.id)
    ).all()
    manager = next((p for p in promoters if p.type == "OPC_MANAGER"), None)
    channel = next((p for p in promoters if p.type == "CHANNEL_CENTER"), None)

    recent_ledgers: list[dict] = []
    if promoters:
        rows = db.scalars(
            select(CommissionLedger)
            .where(or_(*(_visible_ledger(p) for p in promoters)))
            .order_by(desc(CommissionLedger.id))
            .limit(30)
        ).all()
        recent_ledgers = _ledger_list(db, rows)

    policy = distribution(db)
    rules = policy["content"]
    tier_table = [
        {
            "tier": t,
            "label": str(cfg["label"]),
            "min_gmv": str(cfg["min_gmv"]),
            "manager_rate": f"{int(Decimal(str(cfg['manager_rate'])) * 100)}%",
            "channel_rate": f"{int(Decimal(str(cfg['channel_rate'])) * 100)}%",
        }
        for t, cfg in build_tiers(rules).items()
    ]
    return {
        "applications": opc_applications.dashboard_applications(db, user.id),
        "is_manager": manager is not None,
        "is_channel_center": channel is not None,
        "manager": _promoter_dict(db, manager, member=True) if manager else None,
        "channel_center": _promoter_dict(db, channel, member=True) if channel else None,
        "ledgers": recent_ledgers,
        "statement_roles": db.scalars(select(CommissionBill.role).where(
            CommissionBill.owner_user_id == user.id).distinct()).all(),
        "tier_table": tier_table,
        "rules_summary": {
            "revision": policy["revision"],
            "platform_rate": str(rules["platform"])+"%",
            "risk_pool_rate": str(rules["risk"])+"%",
            "channel_pool_rate": str(rules["pool"])+"%",
            "attribution_months": 12,
        },
    }


@router.post("/opc/bind")
def bind_my_attribution(data: BindPromoterIn, user: CurrentUser, db: DB) -> dict:
    """Record commercial intent only. Login and manual binding share one policy."""
    targets, sender = resolve_entries(db, data.entries, data.source, data.invite_code)
    if data.signup_ticket:
        # Completing an invitation is independent of any existing commercial owner.
        finish_signup_invitation(db, user.id, data.signup_ticket, data.personal_from or sender)
        if not targets:
            return dict(bound=False, state="invitation", share_source=share_source(db, user))
    promoter, state = capture_first(db, user.id, targets)
    if not state:
        raise bad_request("专属码无效或不可绑定")
    if state == "conflict":
        raise HTTPException(409, "已有其他有效推广来源，不能重复绑定")
    attr = db.get(UserAttribution, user.id) if state == "active" else None
    result = dict(bound=bool(attr), state=state, owner_promoter_id=promoter.id,
                  valid_until=_aware(attr.valid_until).isoformat() if attr else None,
                  share_source=share_source(db, user),
                  message="已绑定此服务者" if attr else "已记录来源，首笔现金订单支付后生效")
    db.commit()
    return result


# ── Admin operator endpoints ──────────────────────────────────────────────────

@router.get("/admin/opc/promoters")
def admin_list_promoters(
    _: CurrentAdmin,
    db: DB,
    type: str | None = Query(default=None),
) -> dict:
    stmt = select(Promoter).order_by(desc(Promoter.id))
    if type in ("OPC_MANAGER", "CHANNEL_CENTER"):
        stmt = stmt.where(Promoter.type == type)
    items = [_promoter_dict(db, p) for p in db.scalars(stmt).all()]
    return {"items": items}


@router.post("/admin/opc/promoters")
def admin_create_promoter(data: PromoterCreateIn, _: CurrentAdmin, db: DB) -> dict:
    if data.user_id is not None:
        opc_applications.check_new_role(db, data.user_id, data.type)
    opc_applications.validate_channel(db, data.type, data.user_id, data.channel_center_id)
    code = (data.invite_code or "").strip() or generate_promoter_code(
        "OPC" if data.type == "OPC_MANAGER" else "CHN"
    )
    if (db.scalar(select(Promoter.id).where(Promoter.invite_code == code)) is not None
            or db.scalar(select(User.id).where(User.invite_code == code)) is not None):
        raise bad_request("专属邀请码已存在")
    p = Promoter(
        name=data.name.strip(),
        type=data.type,
        status="ACTIVE",
        user_id=data.user_id,
        channel_center_id=data.channel_center_id if data.type == "OPC_MANAGER" else None,
        invite_code=code,
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return _promoter_dict(db, p)


@router.patch("/admin/opc/promoters/{promoter_id}")
def admin_update_promoter(promoter_id: int, data: PromoterUpdateIn, _: CurrentAdmin, db: DB) -> dict:
    p = db.get(Promoter, promoter_id)
    if p is None:
        raise not_found("推广者不存在")
    # Take the member lock before the role lock, as in the application flow.
    if data.user_id is not None and data.user_id != p.user_id:
        opc_applications.check_new_role(db, data.user_id, p.type)
    previous_user = p.user_id
    p = db.get(Promoter, promoter_id, with_for_update=True, populate_existing=True)
    if previous_user != p.user_id:
        raise HTTPException(409, "推广角色已变更，请刷新")
    changing_user = data.user_id is not None and data.user_id != p.user_id
    final_user = data.user_id if changing_user else p.user_id
    final_channel = data.channel_center_id if data.channel_center_id is not None else p.channel_center_id
    if changing_user or data.channel_center_id is not None or data.status == "ACTIVE":
        opc_applications.validate_channel(db, p.type, final_user, final_channel, promoter_id=p.id)
    if data.name is not None:
        p.name = data.name.strip()
    if data.status is not None:
        p.status = data.status
    p.channel_center_id = final_channel
    if changing_user:
        p.user_id = final_user
        p.owner_since = utcnow()
    if changing_user or data.channel_center_id is not None:
        db.flush()
        if changing_user:
            clear_self_attributions(db, p, final_user)
        if final_channel:
            center = db.get(Promoter, final_channel)
            if center.user_id:
                clear_self_attributions(db, center, center.user_id)
    owner = db.get(User, p.user_id) if p.user_id else None
    if p.status == "ACTIVE" and owner is not None and owner.deleted_at is not None:
        db.rollback()
        raise bad_request("关联用户已注销，请先改绑到其他用户再启用")
    db.commit()
    db.refresh(p)
    return _promoter_dict(db, p)


LEDGER_STATES = ("waiting", "ready", "adjusting", "excluded", "settled", "pending_hold", "reversed")


def _ledgers_in_state(db, stmt, status, limit):
    """Filter by the status operators see. Legacy rows keep their stored status, while
    monthly orders use the live state, so the SQL narrows each kind and Python confirms."""
    from app.models import Order, OrderFinance
    stmt = stmt.outerjoin(OrderFinance, OrderFinance.order_id == CommissionLedger.order_id).outerjoin(
        Order, Order.id == CommissionLedger.order_id).where(or_(
            and_(OrderFinance.order_id.is_(None), CommissionLedger.status == status),
            and_(OrderFinance.order_id.is_not(None), settlements.status_filter(status, utcnow()))))
    items, offset = [], 0
    while len(items) < limit:
        rows = db.scalars(stmt.offset(offset).limit(200)).all()
        if not rows:
            break
        items += [item for item in _ledger_list(db, rows) if item["status"] == status]
        offset += 200
    return items[:limit]


@router.get("/admin/opc/ledgers")
def admin_list_ledgers(
    _: CurrentAdmin,
    db: DB,
    status: str | None = Query(default=None),
    promoter_id: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    stmt = select(CommissionLedger).order_by(desc(CommissionLedger.id))
    if promoter_id is not None:
        stmt = stmt.where(
            (CommissionLedger.manager_id == promoter_id) | (CommissionLedger.channel_id == promoter_id)
        )
    if status in LEDGER_STATES:
        items = _ledgers_in_state(db, stmt, status, limit)
    else:
        items = _ledger_list(db, db.scalars(stmt.limit(limit)).all())
    totals = db.execute(
        select(
            func.coalesce(func.sum(CommissionLedger.net_profit), 0),
            func.coalesce(func.sum(CommissionLedger.platform_amt), 0),
            func.coalesce(func.sum(CommissionLedger.risk_amt), 0),
            func.coalesce(func.sum(CommissionLedger.manager_amt), 0),
            func.coalesce(func.sum(CommissionLedger.channel_amt), 0),
        ).where(CommissionLedger.status == "settled")
    ).one()
    return {
        "items": items,
        "summary": {
            "net_profit": f"{Decimal(str(totals[0])):.2f}",
            "platform_amt": f"{Decimal(str(totals[1])):.2f}",
            "risk_amt": f"{Decimal(str(totals[2])):.2f}",
            "manager_amt": f"{Decimal(str(totals[3])):.2f}",
            "channel_amt": f"{Decimal(str(totals[4])):.2f}",
        },
    }


@router.post("/admin/opc/ledgers/{ledger_id}/release")
def admin_release_held_ledger(ledger_id: int, _: CurrentAdmin, db: DB) -> dict:
    """将因主理人暂非 ACTIVE 而挂起的流水人工释放为已结算.

    与退款冲正（reverse_order_commission）同一锁序：先锁订单再锁流水，锁住后重查状态，
    免得把刚冲正的流水改回已结算。"""
    row = db.get(CommissionLedger, ledger_id)
    if row is None:
        raise not_found("分润流水不存在")
    lock_order(db, row.order_id)
    row = db.scalars(
        select(CommissionLedger).where(CommissionLedger.id == ledger_id)
        .with_for_update().execution_options(populate_existing=True)
    ).one()
    from app.models import OrderFinance
    if db.get(OrderFinance, row.order_id):
        raise bad_request("新订单需通过月结，不能提前释放")
    if row.status != "pending_hold":
        raise bad_request("仅支持释放暂挂状态流水")
    row.status = "settled"
    row.note = (row.note or "") + "（已人工释放结算）"
    db.commit()
    db.refresh(row)
    return _ledger_dict(row)


@router.post("/admin/opc/settle-monthly-tiers")
def admin_settle_monthly_tiers(data: SettleMonthIn, _: CurrentAdmin, db: DB) -> dict:
    try:
        rows = settle_monthly_tiers(db, data.stat_month)
    except ValueError as exc:
        raise bad_request(str(exc)) from None
    db.commit()
    return {
        "count": len(rows),
        "items": [
            {
                "promoter_id": r.promoter_id,
                "stat_month": r.stat_month,
                "attributed_gmv": f"{Decimal(str(r.attributed_gmv)):.2f}",
                "tier": r.tier,
            }
            for r in rows
        ],
    }
