"""OPC 主理人 / 渠道服务中心 接口（小程序端 + 运营后台端）."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.deps import CurrentAdmin, CurrentUser, DB
from app.errors import bad_request, not_found
from app.models import AppSetting, CommissionLedger, MonthlyTier, Promoter, User, UserAttribution, utcnow
from app.routers import opc_applications
from app.services.orders import lock_order
from app.services.opc import (
    BEIJING,
    distribution, tier_table as build_tiers,
    bind_user_attribution,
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
    invite_code: str = Field(min_length=1, max_length=32)


class SettleMonthIn(BaseModel):
    # 格式和「须是已结束的月份」由 settle_monthly_tiers（check_stat_month）校验，错误返回 400
    stat_month: str | None = Field(default=None, max_length=16)


def _promoter_dict(db: Session, p: Promoter) -> dict:
    cur_month = month_str(utcnow())
    now = utcnow()
    eff_tier = get_effective_tier(db, p.id, now) if p.type == "OPC_MANAGER" else None
    cur_gmv = promoter_month_gmv(db, p.id, cur_month) if p.type == "OPC_MANAGER" else Decimal("0.00")
    attr_count = db.scalar(
        select(func.count(UserAttribution.user_id)).where(UserAttribution.owner_promoter_id == p.id)
    ) or 0

    if p.type == "OPC_MANAGER":
        settled_sum = db.scalar(
            select(func.coalesce(func.sum(CommissionLedger.manager_amt), 0)).where(
                CommissionLedger.manager_id == p.id, CommissionLedger.status == "settled"
            )
        ) or Decimal("0.00")
    else:
        settled_sum = db.scalar(
            select(func.coalesce(func.sum(CommissionLedger.channel_amt), 0)).where(
                CommissionLedger.channel_id == p.id, CommissionLedger.status == "settled"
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
        "settled_commission": f"{Decimal(str(settled_sum)):.2f}",
        "created_at": p.created_at.isoformat() if p.created_at else None,
    }


def _ledger_list(db, rows):
    keys = [f"opc-order:{row.order_id}" for row in rows]
    versions = dict(db.execute(select(AppSetting.key, AppSetting.value).where(AppSetting.key.in_(keys))).all())
    return [dict(_ledger_dict(row), revision=versions.get(key, 0)) for key, row in zip(keys, rows)]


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
    promoter_ids = [p.id for p in promoters]
    if promoter_ids:
        rows = db.scalars(
            select(CommissionLedger)
            .where(
                (CommissionLedger.manager_id.in_(promoter_ids))
                | (CommissionLedger.channel_id.in_(promoter_ids))
            )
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
        "manager": _promoter_dict(db, manager) if manager else None,
        "channel_center": _promoter_dict(db, channel) if channel else None,
        "ledgers": recent_ledgers,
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
    """小程序用户通过主理人/渠道专属码绑定归属（未绑定或已过期时生效）.

    仍在有效期内归属其他推广者时不改绑，返回 409；再次绑定同一个码照常成功."""
    attr = bind_user_attribution(db, user.id, data.invite_code)
    db.commit()
    if attr is None:
        raise bad_request("专属码无效或不可绑定")
    until = attr.valid_until
    until_day = (until if until.tzinfo else until.replace(tzinfo=UTC)).astimezone(BEIJING).date().isoformat()
    target = db.scalar(select(Promoter.id).where(Promoter.invite_code == data.invite_code.strip()))
    if attr.owner_promoter_id != target:
        raise HTTPException(status_code=409, detail=f"你已归属其他服务者，有效期至 {until_day}")
    return {
        "bound": True,
        "owner_promoter_id": attr.owner_promoter_id,
        "valid_until": until.isoformat(),
        "message": f"绑定成功，归属有效期至 {until_day}",
    }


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
    if data.channel_center_id is not None:
        ch = db.get(Promoter, data.channel_center_id)
        if ch is None or ch.type != "CHANNEL_CENTER":
            raise bad_request("所属渠道服务中心无效")
    code = (data.invite_code or "").strip() or generate_promoter_code(
        "OPC" if data.type == "OPC_MANAGER" else "CHN"
    )
    if db.scalar(select(Promoter.id).where(Promoter.invite_code == code)) is not None:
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
    if data.name is not None:
        p.name = data.name.strip()
    if data.status is not None:
        p.status = data.status
    if data.user_id is not None and data.user_id != p.user_id:
        opc_applications.check_new_role(db, data.user_id, p.type)
        p.user_id = data.user_id
        clear_self_attributions(db, p, data.user_id)
    if data.channel_center_id is not None and p.type == "OPC_MANAGER":
        ch = db.get(Promoter, data.channel_center_id)
        if ch is None or ch.type != "CHANNEL_CENTER":
            raise bad_request("所属渠道服务中心无效")
        p.channel_center_id = data.channel_center_id
    owner = db.get(User, p.user_id) if p.user_id else None
    if p.status == "ACTIVE" and owner is not None and owner.deleted_at is not None:
        db.rollback()
        raise bad_request("关联用户已注销，请先改绑到其他用户再启用")
    db.commit()
    db.refresh(p)
    return _promoter_dict(db, p)


@router.get("/admin/opc/ledgers")
def admin_list_ledgers(
    _: CurrentAdmin,
    db: DB,
    status: str | None = Query(default=None),
    promoter_id: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    stmt = select(CommissionLedger).order_by(desc(CommissionLedger.id)).limit(limit)
    if status in ("settled", "pending_hold", "reversed"):
        stmt = stmt.where(CommissionLedger.status == status)
    if promoter_id is not None:
        stmt = stmt.where(
            (CommissionLedger.manager_id == promoter_id) | (CommissionLedger.channel_id == promoter_id)
        )
    rows = db.scalars(stmt).all()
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
        "items": _ledger_list(db, rows),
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
