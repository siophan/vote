import logging

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import pay
from app.config import get_settings
from app.deps import DB, CurrentUser
from app.errors import not_found
from app.models import Order
from app.pay import NotifyError
from app.schemas import OrderOut
from app.services.orders import lock_order
from app.services.payments import (
    PayAmountMismatch,
    lock_user_order,
    mark_paid,
    on_refund_result,
    record_pay_abnormal,
)
from app.services.presenters import order_out

log = logging.getLogger(__name__)

router = APIRouter(tags=["pay"])


@router.post("/pay/mock/{order_id}/succeed", response_model=OrderOut)
def mock_succeed(order_id: int, db: DB, user: CurrentUser) -> OrderOut:
    """Mock mode only (local dev / tests): pretend WeChat confirmed the payment."""
    if get_settings().WECHAT_PAY_MODE != "mock":
        raise not_found("接口不存在")
    order = lock_user_order(db, user, order_id)
    return order_out(mark_paid(db, order, f"MOCK{order.id}", order.pay_amount, None))


def _fail(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"code": "FAIL", "message": message})


def _client(db: Session) -> pay.PayClient | None:
    try:
        return pay.pay_client_for(db)
    except Exception:
        log.exception("wechat pay client unavailable")
        db.rollback()
        return None


def _handle_notify(db: Session, headers, body: bytes) -> Response:
    client = _client(db)
    if client is None:
        return _fail(500, "系统错误")
    try:
        resource = client.parse_notify(headers, body)
    except NotifyError as exc:
        log.warning("wechat pay notify rejected: %s", exc)
        return _fail(401, "签名错误")
    try:
        out_trade_no = resource["out_trade_no"]
        order_id = db.scalar(select(Order.id).where(Order.out_trade_no == out_trade_no))
        if order_id is None:
            log.warning("wechat pay notify for unknown out_trade_no %s", out_trade_no)
            db.rollback()
            return Response(status_code=204)
        order = lock_order(db, order_id)  # order lock first, as everywhere else
        if resource["trade_state"] != "SUCCESS":
            db.rollback()
            return Response(status_code=204)
        settings = get_settings()
        if resource.get("mchid") != settings.WECHAT_PAY_MCHID or resource.get("appid") != settings.WECHAT_APPID:
            log.error("wechat pay notify merchant/app mismatch on order %s (%s)", order.id, out_trade_no)
            record_pay_abnormal(db, order, resource.get("transaction_id"), resource)
            return Response(status_code=200)  # an ack: retrying cannot fix a foreign notify
        try:
            mark_paid(db, order, resource["transaction_id"], resource["amount"]["total"], resource)
        except PayAmountMismatch:
            return Response(status_code=200)  # already recorded as abnormal; retrying cannot help
        return Response(status_code=204)
    except Exception:
        log.exception("wechat pay notify failed")
        db.rollback()
        return _fail(500, "系统错误")


@router.post("/pay/wechat/notify")
async def wechat_notify(request: Request, db: DB) -> Response:
    if not pay.pay_available():  # off without merchant config
        raise not_found("接口不存在")
    body = await request.body()
    return await run_in_threadpool(_handle_notify, db, request.headers, body)


def _handle_refund_notify(db: Session, headers, body: bytes) -> Response:
    client = _client(db)
    if client is None:
        return _fail(500, "系统错误")
    try:
        resource = client.parse_notify(headers, body)
    except NotifyError as exc:
        log.warning("wechat refund notify rejected: %s", exc)
        return _fail(401, "签名错误")
    try:
        out_refund_no = resource["out_refund_no"]
        if resource.get("mchid") != get_settings().WECHAT_PAY_MCHID:
            log.error("wechat refund notify merchant mismatch on refund %s", out_refund_no)
            on_refund_result(db, out_refund_no, "ABNORMAL", resource.get("refund_id"), resource)
            return Response(status_code=200)  # an ack: retrying cannot fix a foreign notify
        on_refund_result(db, out_refund_no, resource["refund_status"], resource.get("refund_id"), resource)
        return Response(status_code=204)
    except Exception:
        log.exception("wechat refund notify failed")
        db.rollback()
        return _fail(500, "系统错误")


@router.post("/pay/wechat/refund-notify")
async def wechat_refund_notify(request: Request, db: DB) -> Response:
    if not pay.pay_available():  # off without merchant config
        raise not_found("接口不存在")
    body = await request.body()
    return await run_in_threadpool(_handle_refund_notify, db, request.headers, body)
