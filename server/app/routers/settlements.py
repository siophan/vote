"""OPC finance console and promoter-scoped monthly statements."""
from datetime import timedelta
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.deps import CurrentAdmin, CurrentUser, DB
from app.errors import bad_request, not_found
from app.models import (CommissionBill as Bill, CommissionPosting as Posting, FinanceChange,
                        Order, OrderFinance, Promoter, User, utcnow)
from app.services import after_sales, opc, settlements as svc
from app.services.work_export import spreadsheet

router = APIRouter(tags=["opc"])
ADMIN = "/admin/opc/finance"
LABELS = dict(waiting="待过退货期", pending_hold="暂挂", ready="待结算", settled="已结算",
              reversed="已退款或取消", adjusting="下期冲回", excluded="不计分润", unpaid="未支付")
BILL_STATES = dict(pending="待审核", approved="待打款", paid="已打款", carried="负额结转", cleared="已核销")


class Update(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    kind: Literal["shipping", "partial"]
    amount: int = Field(strict=True, ge=0, le=2147483647)
    before: int | None = None
    reference: str = Field(min_length=1, max_length=80)
    note: str = Field(min_length=1, max_length=200)


class Action(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    action: Literal["approve", "paid"]
    reference: str = Field(default="", max_length=100)
    expected_due: int = Field(strict=True)
    expected_owner_user_id: int = Field(strict=True, gt=0)
    expected_current_user_id: int | None = Field(default=None, strict=True, gt=0)


def commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "凭证或账期重复，请刷新核对") from None


def rates(b):
    rules = b["rules"]
    if b["manager"]:
        tier = rules["tiers"][b["tier"]-1]
        return tier["manager"], tier["channel"]
    return 0, rules["pool"] if b["channel"] else 0


def info(db, order, f, now, *, pending=None, cache=None):
    b = f.basis
    mr, cr = rates(b)
    status = svc.state(db, order, f, now, pending=pending, cache=cache)
    end = opc._aware(order.completed_at) + timedelta(days=7) if order.completed_at else None
    item = dict(id=order.id, status=status, label=LABELS[status], period=f.posted_period, return_end=end,
                manager_rate=mr, channel_rate=cr, paid_at=order.paid_at, order_status=order.status,
                **{k:v for k,v in b.items() if k != "rules"},
                **svc.figures(f, bool(order.source_promoter_id and order.paid_at and order.status != "refunded")))
    if order.paid_at and not order.source_promoter_id and (b["manager"] or b["channel"]):
        # The source was rejected at payment. Keep the candidate in the snapshot for
        # audit only, and never present the order under that promoter.
        item.update(manager=None, channel=None, manager_name="", channel_name="", tier=None,
                    manager_rate=0, channel_rate=0, candidate_manager=b["manager"],
                    candidate_channel=b["channel"])
    if order.abnormal_receipt is not None:
        # An abnormal transaction never shipped. Do not count the quoted sale,
        # shipping or cost as realized revenue or expenses in the export.
        item.update(abnormal_payment=True, paid=order.abnormal_receipt,
                    refunded=order.abnormal_receipt if order.status == "refunded" else 0,
                    receipt=0, freight=0, cost=0, shipping=0, profit=0, shipping_source="none")
    elif order.paid_at is None:
        # Keep the quote for the detail view, separate from realized amounts in reports.
        item.update(quoted_paid=b["paid"], quoted_freight=b["freight"], paid=0, freight=0,
                    receipt=0, cost=0, shipping=0, profit=0, shipping_source="none")
    return item


def status_filter(status, now):
    """A SQL superset of svc.state() for one status, so listings skip impossible rows.
    The exact status is still computed in Python."""
    posted = OrderFinance.posted_period.is_not(None)
    unposted = OrderFinance.posted_period.is_(None)
    ended = Order.status.in_(("refunded", "closed", "cancelled"))
    live = ~Order.status.in_(("refunded", "closed", "cancelled", "refunding"))
    paid = Order.paid_at.is_not(None)
    sourced = paid & Order.source_promoter_id.is_not(None) & live
    return {
        "adjusting": posted & OrderFinance.dirty.is_(True),
        "settled": posted & OrderFinance.dirty.is_(False) & (Order.status != "refunded"),
        "reversed": (posted & OrderFinance.dirty.is_(False)) | (unposted & ended),
        "pending_hold": unposted & ((Order.status == "refunding") | sourced),
        "unpaid": unposted & Order.paid_at.is_(None) & live,
        "excluded": unposted & paid & live,
        "waiting": unposted & sourced,
        "ready": unposted & sourced & (Order.status == "completed") & Order.completed_at.is_not(None)
                 & (Order.completed_at < now - timedelta(days=after_sales.AFTER_SALE_DAYS)),
    }.get(status)


def records(db, status, order_id, pid):
    query = select(Order, OrderFinance).join(OrderFinance, Order.id == OrderFinance.order_id)
    now = utcnow()
    if status:
        condition = status_filter(status, now)
        if condition is None:
            return
        query = query.where(condition)
    if order_id:
        query = query.where(Order.id == order_id)
    if pid:
        # An order whose source was dropped at payment belongs to nobody.
        query = query.where(Order.source_promoter_id.is_not(None) | Order.paid_at.is_(None),
                            (OrderFinance.basis["manager"].as_integer() == pid) |
                            (OrderFinance.basis["channel"].as_integer() == pid))
    cache = {}
    result = db.execute(query.order_by(Order.id.desc()).execution_options(yield_per=150))
    for rows in result.partitions():
        pending = svc.pending_cases(db, [order.id for order, _ in rows])
        for order, f in rows:
            item = info(db, order, f, now, pending=pending, cache=cache)
            if not status or item["status"] == status:
                yield item


@router.get(ADMIN + "/orders")
def orders(db: DB, _: CurrentAdmin, status: str = "", order_id: int | None = None,
           pid: int | None = None, offset: int = Query(0, ge=0)):
    from itertools import islice
    items = list(islice(records(db, status, order_id, pid), offset, offset+31))
    return dict(items=items[:30], more=len(items)>30)


@router.get(ADMIN + "/orders/{oid}")
def detail(oid: int, db: DB, _: CurrentAdmin):
    f = db.get(OrderFinance, oid)
    if not f:
        raise not_found("仅新现金订单有财务快照")
    item = info(db, db.get(Order, oid), f, utcnow())
    changes = db.scalars(select(FinanceChange).where(FinanceChange.order_id == oid).order_by(FinanceChange.id))
    item["changes"] = [dict(kind=c.kind, amount=c.amount, note=c.note, reference=c.reference,
                            actor=c.actor, at=c.created_at) for c in changes]
    if item.get("abnormal_payment"):
        for change in item["changes"]:
            if change["kind"] == "refund" and change["amount"] != item["refunded"]:
                # Keep old audit records intact and distinguish them from the verified receipt.
                change["recorded_amount"] = change["amount"]
                change["amount"] = item["refunded"]
    item["postings"] = [dict(period=p.period, **p.figures["delta"]) for p in db.scalars(
        select(Posting).where(Posting.order_id == oid).order_by(Posting.period))]
    return item


def admin_only(actor):
    if actor.role != "admin":
        raise HTTPException(403, "仅管理员可执行财务核实与结算")


@router.post(ADMIN + "/orders/{oid}")
def update(oid: int, data: Update, db: DB, actor: CurrentAdmin):
    if data.kind == "partial":
        admin_only(actor)
    try:
        svc.change(db, oid, data, actor)
        commit(db)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "凭证编号已登记") from None
    return detail(oid, db, actor)


@router.post(ADMIN + "/close")
def close(db: DB, actor: CurrentAdmin):
    admin_only(actor)
    result = svc.close_due(db)
    commit(db)
    return result


def bill_dict(b, private=False):
    result = dict(id=b.id, name=b.name, pid=b.promoter_id, role=b.role, period=b.period,
                  amount=int(b.amount), carry=int(b.carry), due=int(b.amount+b.carry), state=b.state,
                  label=BILL_STATES[b.state], reviewed_at=b.reviewed_at, paid_at=b.paid_at)
    if not private:
        if b.owner_user_id is None and b.state in ("pending", "approved"):
            result["label"] = "收款人待核对"
        result.update(owner_user_id=b.owner_user_id, reference=b.reference, reviewed_by=b.reviewed_by, paid_by=b.paid_by)
    return result


def list_bills(db, pid, period, offset, owner_id=None, role=None):
    stmt = select(Bill).order_by(Bill.period.desc(), Bill.id.desc())
    if role:
        stmt = stmt.where(Bill.role == role)
    if owner_id is not None:
        stmt = stmt.where(Bill.owner_user_id == owner_id)
    if pid:
        stmt = stmt.where(Bill.promoter_id == pid)
    if period:
        stmt = stmt.where(Bill.period == period)
    results = db.scalars(stmt.offset(offset).limit(31)).all()
    return dict(items=[bill_dict(b, owner_id is not None) for b in results[:30]], more=len(results)>30)


@router.get(ADMIN + "/bills")
def bills(db: DB, _: CurrentAdmin, pid: int | None = None, period: str = "",
          offset: int = Query(0, ge=0)):
    return list_bills(db, pid, period, offset)


@router.get("/me/opc/bills")
def mine(db: DB, user: CurrentUser, pid: int | None = Query(None, gt=0), offset: int = Query(0, ge=0),
         role: Literal["OPC_MANAGER", "CHANNEL_CENTER"] | None = None):
    if not pid:
        if not role:
            raise bad_request("请选择账单身份")
        return list_bills(db, None, "", offset, owner_id=user.id, role=role)
    p = db.get(Promoter, pid)
    if not p or (p.user_id != user.id and not db.scalar(select(Bill.id).where(
        Bill.promoter_id == pid, Bill.owner_user_id == user.id).limit(1))):
        raise not_found("账单不存在")
    return list_bills(db, pid, "", offset, owner_id=user.id, role=role)


def lines(db, bill):
    manager = bill.role == "OPC_MANAGER"
    field = Posting.manager_bill_id if manager else Posting.channel_bill_id
    stmt = select(Posting, OrderFinance).join(OrderFinance, OrderFinance.order_id == Posting.order_id).where(
        field == bill.id).order_by(Posting.order_id)
    for line, f in db.execute(stmt):
        b = f.basis
        d = line.figures["delta"]
        yield dict(order=line.order_id, tier=b["tier"], revision=b["revision"],
                   kind="退款调整" if line.figures["kind"] == "refund" else "订单分润",
                   profit=d["net_profit"], rate=rates(b)[0 if manager else 1],
                   amount=d["manager_amt" if manager else "channel_amt"])


@router.get("/me/opc/bills/{bid}")
def mine_detail(bid: int, db: DB, user: CurrentUser):
    b = db.get(Bill, bid)
    if not b or b.owner_user_id != user.id:
        raise not_found("账单不存在")
    return dict(bill=bill_dict(b, True), items=list(lines(db,b)))


@router.get(ADMIN + "/bills/{bid}")
def statement(bid: int, db: DB, _: CurrentAdmin):
    b = db.get(Bill, bid)
    if not b:
        raise not_found("账单不存在")
    details = bill_dict(b)
    details["current_user_id"] = db.get(Promoter, b.promoter_id).user_id
    return dict(bill=details, items=list(lines(db,b)))


@router.post(ADMIN + "/bills/{bid}")
def review(bid: int, data: Action, db: DB, actor: CurrentAdmin):
    admin_only(actor)
    b = db.scalar(select(Bill).where(Bill.id == bid).with_for_update())
    if not b:
        raise not_found("账单不存在")
    if not b.owner_user_id:
        raise bad_request("出账时未关联收款会员，账单已暂挂，请先核对")
    if b.owner_user_id != data.expected_owner_user_id:
        raise HTTPException(409, "收款会员不符，请重新核对原账单")
    owner = db.get(User, b.owner_user_id, with_for_update=True, populate_existing=True)
    if not owner or owner.deleted_at or owner.frozen:
        raise bad_request("原收款会员状态异常，账单暂挂")
    promoter = db.get(Promoter, b.promoter_id, with_for_update=True, populate_existing=True)
    current = (data.expected_current_user_id if "expected_current_user_id" in data.model_fields_set
               else data.expected_owner_user_id)
    if current != promoter.user_id:
        raise HTTPException(409, "推广身份已改绑，请刷新后核对原收款会员")
    due = int(b.amount + b.carry)
    if due != data.expected_due:
        raise bad_request("应结金额已变化，请刷新")
    if data.action == "approve" and b.state == "pending":
        b.reviewed_by, b.reviewed_at = actor.id, utcnow()
        b.state = "approved" if due > 0 else "carried" if due < 0 else "cleared"
    elif data.action == "paid" and b.state == "approved" and data.reference and due > 0:
        if promoter.status != "ACTIVE":
            raise bad_request("推广角色已暂停，暂不能登记打款")
        b.paid_by, b.paid_at, b.reference, b.state = actor.id, utcnow(), data.reference, "paid"
    else:
        raise bad_request("请核对审核状态或打款凭证，不可重复操作")
    commit(db)
    return bill_dict(b)


def yuan(value):
    return Decimal(value).scaleb(-2)


@router.post(ADMIN + "/export")
def export(db: DB, _: CurrentAdmin, bid: int | None = None, pid: int | None = None,
           status: str = "", order_id: int | None = None):
    def rows():
        if bid:
            result = statement(bid, db, _)
            b = result["bill"]
            yield ["账期","推广者ID","推广者","身份","订单","类型","规则版本","档位","净利润变动","比例","应结分润","状态","打款凭证","原收款会员ID","当前关联会员ID"]
            for item in result["items"]:
                yield [b["period"],b["pid"],b["name"],"主理人" if b["role"]=="OPC_MANAGER" else "渠道商",
                       item["order"],item["kind"],item["revision"],item["tier"] or "自营",yuan(item["profit"]),
                       str(item["rate"])+"%",yuan(item["amount"]),b["label"],b["reference"],
                       b["owner_user_id"] or "未关联，暂挂",b["current_user_id"] or "未关联"]
            yield ["上期结转",yuan(b["carry"]),"本期合计",yuan(b["due"])]
        else:
            yield ["订单","商品","主理人","渠道","档位","规则版本","用户实付","用户运费","商品实收","供货成本","运费来源","运费",
                   "已退款","净利润","主理人比例","主理人金额","渠道比例","渠道金额","状态","最近入账期"]
            for r in records(db, status, order_id, pid):
                yield [r["id"],r["product"],r["manager_name"],r["channel_name"],r["tier"] or "—",r["revision"],
                       yuan(r["paid"]),yuan(r["freight"]),yuan(r["receipt"]),yuan(r["cost"]),
                       "未发货" if r["shipping_source"]=="none" else "实际" if r["shipping_source"]=="actual" else "模板",yuan(r["shipping"]),yuan(r["refunded"]),
                       yuan(r["profit"]),str(r["manager_rate"])+"%",yuan(r["manager_amt"]),str(r["channel_rate"])+"%",
                       yuan(r["channel_amt"]),r["label"],r["period"]]
    return Response(spreadsheet(rows(), "finance"), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="commission.xlsx"', "Cache-Control":"no-store"})
