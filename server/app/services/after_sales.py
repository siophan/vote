"""Every transition is serialized by the parent order lock, including payment callbacks."""
from datetime import UTC, timedelta
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.errors import bad_request, not_found
from app.models import AppSetting, utcnow
from app.services.ledger import lock_user

PREFIX = "after-sale:"
OPEN = ("pending", "accepted")
ELIGIBLE = ("pending_shipment", "shipped", "completed")
AFTER_SALE_DAYS = 7  # 已完成订单的售后期限（自完成起）
WINDOW_CLOSED = "已超过售后期限，如有问题请联系客服"
LABELS = {"pending": "待受理", "accepted": "已受理", "rejected": "已驳回",
          "refunding": "退款处理中", "failed": "退款待核实", "refunded": "已退回"}


class Apply(BaseModel):
    reason: str = Field(min_length=1, max_length=300)


class Decision(BaseModel):
    case_id: str
    action: Literal["accept", "reject", "approve"]
    note: str = Field(default="", max_length=300)


def attach_cases(db, orders):
    lookup = {PREFIX + str(o.id): o for o in orders}
    if lookup:
        for row in db.scalars(select(AppSetting).where(AppSetting.key.in_(lookup))):
            lookup[row.key].after_sale = row.value
    return orders


def current(db, order):
    return db.get(AppSetting, PREFIX + str(order.id), populate_existing=True)


def any_open(db, order_ids) -> bool:
    """Whether any of these orders has an after-sale case still awaiting a decision."""
    keys = [PREFIX + str(i) for i in order_ids]
    return bool(keys) and any(row.value["status"] in OPEN for row in db.scalars(
        select(AppSetting).where(AppSetting.key.in_(keys)).execution_options(populate_existing=True)))


def check_clear(db, order):
    row = current(db, order)
    if row and row.value["status"] in OPEN:
        raise bad_request("该订单有未处理的售后申请，请先处理售后")


def has_pending_case(db, order) -> bool:
    """售后尚未了结（待受理 / 已受理 / 退款处理中 / 退款待核实）：自动确认收货时跳过。"""
    row = current(db, order)
    return bool(row and row.value["status"] in (*OPEN, "refunding", "failed"))


def window_closed(order, now=None) -> bool:
    """已完成订单只在完成后 AFTER_SALE_DAYS 天内可申请售后。completed_at 为空的旧订单
    按发货时间算；两者都为空（无从判断）时不限。"""
    if order.status != "completed":
        return False
    since = order.completed_at or order.shipped_at
    if since is None:
        return False
    since = since if since.tzinfo else since.replace(tzinfo=UTC)
    return (now or utcnow()) - since > timedelta(days=AFTER_SALE_DAYS)


def transition(row, status, note="", admin_id=None, case_id=None):
    previous = row.value or {}
    case_id = case_id or previous["id"]
    item = dict(case_id=case_id, at=utcnow().isoformat(), label=LABELS[status], note=note.strip())
    if admin_id:
        item["operator"] = admin_id
    row.value = dict(id=case_id, status=status, label=LABELS[status], active=status in OPEN,
                     history=[*previous.get("history", []), item])


def apply(db, user, order_id, data):
    from app.services.orders import lock_order
    order = lock_order(db, order_id)
    if order.user_id != user.id:
        raise not_found("订单不存在")
    # Serialize with delete_account until it can see the new case or we see deletion.
    if lock_user(db, user.id).deleted_at is not None:
        raise HTTPException(status_code=401, detail="请先登录")
    if order.status not in ELIGIBLE or order.product.kind != "goods":
        raise bad_request("当前订单不支持商品售后")
    if window_closed(order):
        raise bad_request(WINDOW_CLOSED)
    if not data.reason.strip():
        raise bad_request("请填写售后原因")
    row = current(db, order)
    if row and row.value["status"] != "rejected":
        raise bad_request("请勿重复申请售后")
    if row is None:
        row = AppSetting(key=PREFIX + str(order.id))
        db.add(row)
    transition(row, "pending", data.reason, case_id=uuid4().hex)
    db.commit()
    return row.value


def review(db, admin, order_id, data):
    from app.services.orders import lock_order, return_redemption
    from app.services.payments import start_refund
    order = lock_order(db, order_id)
    row = current(db, order)
    expected = "pending" if data.action == "accept" else "accepted"
    if (not row or order.status not in ELIGIBLE or row.value["id"] != data.case_id
            or row.value["status"] != expected):
        raise bad_request("申请状态已变更，请刷新")
    if data.action == "reject" and not data.note.strip():
        raise bad_request("请填写驳回原因")
    state = {"accept":"accepted", "reject":"rejected", "approve":"refunding"}[data.action]
    transition(row, state, data.note, admin.id)
    if data.action != "approve":
        db.commit()
    elif order.is_cash:
        start_refund(db, order, restock=order.status == "pending_shipment")
    else:
        transition(row, "refunded", "小红花已退回")
        return_redemption(db, order, cancelled=False)
    db.refresh(row)
    return row.value


def payment_event(db, order, state, note=""):
    row = current(db, order)
    if row and row.value["status"] in ("refunding", "failed"):
        transition(row, state, note)
