"""V2. Amounts are integer cents. Callers lock the order before changing its basis."""
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select, text

from app.errors import bad_request
from app.models import (AppSetting, CommissionBill, CommissionLedger, CommissionPosting,
                        FinanceChange, Order, OrderFinance, Promoter, utcnow)
from app.services import after_sales, opc
from app.services.orders import lock_order

KEYS = ("net_profit", "platform_amt", "risk_amt", "manager_amt", "channel_amt")


def freeze(db, order, product):
    """Freeze effective marginal rates and recipients before requesting payment."""
    p = db.get(Promoter, order.source_promoter_id) if order.source_promoter_id else None
    manager = p if p and p.type == "OPC_MANAGER" else None
    channel = db.get(Promoter, p.channel_center_id) if manager and p.channel_center_id else (
        p if p and not manager else None)
    policy = opc.distribution(db)
    tier = opc.get_effective_tier(db, manager.id, order.created_at, settle=True) if manager else None
    basis = dict(
        product=product.name, cost=product.cost_cents * order.quantity,
        template=product.shipping_cost_cents, freight=product.buyer_shipping_cents,
        paid=order.pay_amount, deduct=order.deduct_cash, gross=order.cash_total,
        manager=manager.id if manager else None, channel=channel.id if channel else None,
        manager_name=manager.name if manager else "", channel_name=channel.name if channel else "",
        tier=tier, revision=policy["revision"], rules=policy["content"])
    db.add(OrderFinance(order_id=order.id, basis=basis))


def amounts(f):
    b = f.basis
    shipping = f.actual_shipping if f.actual_shipping is not None else b["template"]
    receipt = b["paid"] - b["freight"]
    return dict(receipt=receipt, shipping=shipping, shipping_source="actual" if f.actual_shipping is not None
                else "template", refunded=f.refunded, profit=receipt-b["cost"]-shipping-f.refunded)


def figures(f, eligible):
    b = f.basis
    result = amounts(f)
    cents = max(0, result["profit"]) if eligible else 0
    split = opc.calc_commission(Decimal(cents).scaleb(-2), "MANAGER" if b["manager"] else "CHANNEL_SELF",
                                b["tier"], b["rules"])
    return result | {k: int(getattr(split, k)*100) for k in KEYS}


def suspended(db, order, f, *, lock=False, cache=None):
    """`cache` (promoter id -> (status, user id)) serves read-only listings."""
    owners = {order.user_id}
    for pid in (f.basis["manager"], f.basis["channel"]):
        if pid:
            if cache is not None and pid in cache:
                status, user_id = cache[pid]
            else:
                actor = db.get(Promoter, pid, populate_existing=True, with_for_update=lock)
                status, user_id = actor.status, actor.user_id
                if cache is not None:
                    cache[pid] = status, user_id
            if status != "ACTIVE" or user_id in owners:
                return True
            if user_id is not None:
                owners.add(user_id)
    return False


def refresh(db, order, f):
    """Refresh the estimate until close. Posted rows only change in the next batch."""
    b = f.basis
    result = figures(f, bool(order.source_promoter_id and order.paid_at and order.status != "refunded"))
    order.net_profit_cents = 0 if order.status == "refunded" else max(0, result["profit"])
    row = db.scalar(select(CommissionLedger).where(CommissionLedger.order_id == order.id))
    if f.posted_period:
        f.dirty = True
        db.flush()
        return row
    if not row and result["net_profit"]:
        row = CommissionLedger(order_id=order.id, manager_id=b["manager"], channel_id=b["channel"],
                               tier_snapshot=b["tier"], source_type="MANAGER" if b["manager"] else "CHANNEL_SELF",
                               channel_account_label="" if b["channel"] else "平台待分配")
        db.add(row)
        db.add(AppSetting(key=f"opc-order:{order.id}", value=b["revision"]))
    if row:
        if order.status == "refunded":
            row.status, row.reversed_at = "reversed", order.refunded_at
        else:
            for k in KEYS:
                setattr(row, k, Decimal(result[k]).scaleb(-2))
            row.status = ("excluded" if not result["net_profit"] else
                          "pending_hold" if suspended(db, order, f) else "waiting")
    db.flush()
    return row


def record_full_refund(db, order, f, reason, refund_amount=None):
    # The payment row is the actual final leg, after any earlier partial refunds.
    # An abnormal transaction may have collected less or more than the quote.
    ref = f"full:{order.id}"
    if db.scalar(select(FinanceChange.id).where(FinanceChange.reference == ref)):
        return
    amount = refund_amount if refund_amount is not None else order.pay_amount - f.refunded
    if amount <= 0:
        return
    db.add(FinanceChange(order_id=order.id, kind="refund", amount=amount,
                         reference=ref, note=reason[:200]))
    f.refunded += amount
    f.changed_at = order.refunded_at or utcnow()
    refresh(db, order, f)


def change(db, oid, data, actor):
    order = lock_order(db, oid)
    f = db.get(OrderFinance, oid)
    ref = data.kind + ":" + data.reference
    previous = db.scalar(select(FinanceChange).where(FinanceChange.reference == ref))
    if previous:
        if previous.order_id == oid and previous.amount == data.amount:
            return
        raise bad_request("凭证编号已被使用")
    if not f or not order.paid_at or order.status not in ("pending_shipment", "shipped", "completed"):
        raise bad_request("仅支持已支付且未退款的新现金订单")
    if data.kind == "shipping":
        if f.posted_period:
            raise bad_request("已结算订单的运费不可改写")
        if data.before != f.actual_shipping:
            raise bad_request("运费已变更，请刷新")
        f.actual_shipping = data.amount
    else:
        if not data.amount or f.refunded + data.amount >= order.pay_amount:
            raise bad_request("仅登记已核实的部分退款，退清请使用订单退款")
        if after_sales.has_pending_case(db, order):
            raise bad_request("售后处理中，暂不可登记")
        f.refunded += data.amount
        f.changed_at = utcnow()
    db.add(FinanceChange(order_id=oid, kind=data.kind, reference=ref, amount=data.amount,
                         actor=actor.id, note=data.note))
    refresh(db, order, f)


def pending_cases(db, order_ids):
    """Batch form of after_sales.has_pending_case for listings."""
    keys = {after_sales.PREFIX + str(i): i for i in order_ids}
    rows = db.scalars(select(AppSetting).where(AppSetting.key.in_(keys))) if keys else ()
    return {keys[r.key] for r in rows if r.value["status"] in (*after_sales.OPEN, "refunding", "failed")}


def state(db, order, f, now, *, pending=None, cache=None):
    """`pending` (order ids with an open case) and `cache` serve read-only listings."""
    if f.posted_period:
        if f.dirty:
            return "adjusting"
        return "reversed" if order.status == "refunded" or amounts(f)["profit"] <= 0 else "settled"
    if order.status in ("refunded", "closed", "cancelled"):
        return "reversed"
    if order.status == "refunding":
        return "pending_hold"
    if not order.paid_at:
        return "unpaid"
    if not order.source_promoter_id or amounts(f)["profit"] <= 0:
        return "excluded"
    open_case = order.id in pending if pending is not None else after_sales.has_pending_case(db, order)
    if open_case or suspended(db, order, f, cache=cache):
        return "pending_hold"
    if order.status != "completed" or not order.completed_at or not after_sales.window_closed(order, now):
        return "waiting"
    return "ready"


def close_due(db, now=None):
    """Once per Beijing payment month. Unready orders roll forward, never backdate."""
    now = opc._aware(now or utcnow())
    local = now.astimezone(opc.BEIJING)
    if local.day < 10:
        return dict(count=0, message="每月 10 日起可生成当期账单")
    period = opc.month_str(now)
    key = "opc-close:" + period
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(1330660162)"))
    if db.get(AppSetting, key):
        return dict(count=0, message="本月已执行，未重复结算")
    cutoff = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    ids = db.scalars(select(Order.id).join(OrderFinance).where(
        Order.paid_at < cutoff,
        ((OrderFinance.posted_period.is_(None) & (Order.status == "completed") &
          Order.source_promoter_id.is_not(None)) | OrderFinance.dirty.is_(True))
    ).order_by(Order.id)).all()
    count = 0
    totals = defaultdict(int)
    # Link each leg to its statement only after the totals and bill IDs are known.
    legs = defaultdict(list)
    payees = {}
    for oid in ids:
        order = lock_order(db, oid)
        f = db.get(OrderFinance, oid, populate_existing=True)
        if f.posted_period:
            if (not f.dirty or not f.changed_at or opc._aware(f.changed_at) > now
                    or order.status == "refunding" or after_sales.has_pending_case(db, order)):
                continue
        elif state(db, order, f, now) != "ready":
            continue
        row = db.scalar(select(CommissionLedger).where(CommissionLedger.order_id == oid).with_for_update())
        if not row:
            continue
        previous = None
        if f.posted_period:
            previous = db.get(CommissionPosting, (oid, f.posted_period))
            original = db.scalar(select(CommissionPosting).where(CommissionPosting.order_id == oid)
                                 .order_by(CommissionPosting.period).limit(1))
            if not previous or not original:
                raise bad_request(f"订单 #{oid} 缺少历史入账明细，请先核对")
        elif suspended(db, order, f, lock=True):
            continue
        values = figures(f, True)
        delta = {k: values[k] - (previous.figures["total"][k] if previous else 0) for k in KEYS}
        values_for_audit = dict(total=values, delta=delta, kind="refund" if previous else "sale")
        posting = CommissionPosting(order_id=oid, period=period, manager_id=row.manager_id,
                                    channel_id=row.channel_id, figures=values_for_audit, created_at=now)
        for pid, leg in ((row.manager_id, "manager"), (row.channel_id, "channel")):
            if not pid:
                continue
            if previous:
                original_id = getattr(original, leg + "_bill_id")
                bill = db.get(CommissionBill, original_id) if original_id else None
                if not bill or bill.promoter_id != pid:
                    raise bad_request(f"订单 #{oid} 缺少原收款账单，请先核对")
                owner, name, role = bill.owner_user_id, bill.name, bill.role
            else:
                p = db.get(Promoter, pid)
                owner, name, role = p.user_id, p.name, p.type
            key_payee = (pid, owner)
            totals[key_payee] += delta[leg + "_amt"]
            legs[key_payee].append((posting, leg))
            payees[key_payee] = (name, role)
        for k in KEYS:
            setattr(row, k, Decimal(values[k]).scaleb(-2))
        row.status = "settled" if values["net_profit"] else "reversed"
        if row.status == "reversed":
            row.reversed_at = now
        f.posted_period, f.dirty = period, False
        count += 1
    bills = {}
    for (pid, owner), amount in totals.items():
        last = db.scalar(select(CommissionBill).where(
            CommissionBill.promoter_id == pid, CommissionBill.owner_user_id == owner,
            CommissionBill.period < period).order_by(CommissionBill.period.desc()).limit(1))
        carry = min(0, int(last.amount + last.carry)) if last else 0
        name, role = payees[pid, owner]
        bill = CommissionBill(period=period, promoter_id=pid, owner_user_id=owner, name=name,
                              role=role, amount=amount, carry=carry)
        bills[pid, owner] = bill
        db.add(bill)
    db.flush()
    for payee, entries in legs.items():
        for posting, leg in entries:
            setattr(posting, leg + "_bill_id", bills[payee].id)
            db.add(posting)
    db.add(AppSetting(key=key, value=dict(at=now.isoformat(), count=count)))
    db.flush()
    return dict(count=count, message=f"{period} 已入账 {count} 笔，生成 {len(totals)} 张对账单")
