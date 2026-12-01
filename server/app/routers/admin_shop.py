"""Operator APIs for the cash mall: refunds (spec §3 运营端)."""

from fastapi import APIRouter, Depends

from app.deps import DB, get_current_admin
from app.routers.admin import order_admin_out
from app.schemas import OrderAdminOut, RefundOfflineIn
from app.services.payments import mark_refund_offline, refund_order, retry_refund

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(get_current_admin)])


@router.post("/orders/{order_id}/refund", response_model=OrderAdminOut)
def admin_refund(order_id: int, db: DB) -> OrderAdminOut:
    return order_admin_out(refund_order(db, order_id))


@router.post("/orders/{order_id}/refund/retry", response_model=OrderAdminOut)
def admin_refund_retry(order_id: int, db: DB) -> OrderAdminOut:
    return order_admin_out(retry_refund(db, order_id))


@router.post("/orders/{order_id}/refund/mark-offline", response_model=OrderAdminOut)
def admin_refund_mark_offline(order_id: int, data: RefundOfflineIn, db: DB) -> OrderAdminOut:
    return order_admin_out(mark_refund_offline(db, order_id, data.note))
