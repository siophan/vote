"""Shipping, and reporting it to WeChat (小程序发货信息管理服务 / upload_shipping_info).

The mini program is under 发货信息管理: money paid by WeChat Pay stays frozen until the shipment
is reported. Reporting is best-effort: a failure never blocks shipping; the order keeps
`shipping_reported = false` with the reason, and the operator can report again from the console.
"""

import logging
import re
from datetime import UTC, datetime, timedelta, timezone

import httpx
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import bad_request
from app.models import Order
from app.schemas import ShipIn
from app.services.orders import lock_order
from app.wechat import MiniApi, MiniApiError
from app.wechat import mini_api as _default_mini_api

log = logging.getLogger(__name__)

EXPRESS = 1
LOCAL_DELIVERY = 2
VIRTUAL = 3
PICKUP = 4
GOODS_LOGISTICS = frozenset({EXPRESS, LOCAL_DELIVERY, PICKUP})

# delivery_id → name, from get_delivery_list (checked against the live API on 2026-12-03).
EXPRESS_COMPANIES = {
    "SF": "顺丰速运",
    "ZTO": "中通快递",
    "YTO": "圆通速递",
    "YD": "韵达速递",
    "STO": "申通快递",
    "JTSD": "极兔速递",
    "JD": "京东快递",
    "EMS": "EMS",
    "YZPY": "邮政快递包裹",
    "DBL": "德邦快递",
}

# The pay order already has shipping info at WeChat: nothing more to report.
ALREADY_SHIPPED = frozenset({10060002, 10060003, 10060023})
REPORTABLE_STATUSES = frozenset({"shipped", "completed"})
ITEM_DESC_MAX = 120
CHINA_TZ = timezone(timedelta(hours=8))


def mini_api() -> MiniApi:
    return _default_mini_api()


def reporting_enabled() -> bool:
    """Real WeChat payments (not mock) with the credentials upload_shipping_info needs."""
    s = get_settings()
    return s.WECHAT_PAY_MODE != "mock" and bool(s.WECHAT_APPID and s.WECHAT_SECRET and s.WECHAT_PAY_MCHID)


def needs_report(order: Order) -> bool:
    """A shipped order paid through WeChat whose shipment WeChat has not been told about."""
    return (
        order.is_cash and bool(order.transaction_id) and order.status in REPORTABLE_STATUSES
        and order.logistics_type is not None and not order.shipping_reported
    )


def report_needed(order: Order) -> bool:
    return reporting_enabled() and needs_report(order)


def mask_phone(phone: str) -> str | None:
    """Contact for WeChat: masked, but the last 4 digits must stay visible."""
    p = re.sub(r"[\s-]", "", phone or "")
    if not p:
        return None
    return p if len(p) <= 7 else f"{p[:3]}****{p[-4:]}"


def _item_desc(order: Order) -> str:
    return f"{order.product.name}*{order.quantity}"[:ITEM_DESC_MAX]


def build_payload(order: Order, now: datetime) -> dict:
    item: dict = {"item_desc": _item_desc(order)}
    if order.logistics_type == EXPRESS:
        item = {"tracking_no": order.tracking_no, "express_company": order.express_company, **item}
        phone = mask_phone((order.address or {}).get("phone", ""))
        if phone:
            item["contact"] = {"receiver_contact": phone}
    return {
        "order_key": {
            "order_number_type": 1,
            "mchid": get_settings().WECHAT_PAY_MCHID,
            "out_trade_no": order.out_trade_no,
        },
        "logistics_type": order.logistics_type,
        "delivery_mode": 1,
        "shipping_list": [item],
        "upload_time": now.astimezone(CHINA_TZ).isoformat(timespec="milliseconds"),
        "payer": {"openid": order.user.openid},
    }


def _upload(order: Order) -> str | None:
    """Report `order`; None on success, else why it failed."""
    try:
        mini_api().upload_shipping_info(build_payload(order, datetime.now(UTC)))
    except MiniApiError as exc:
        if exc.errcode in ALREADY_SHIPPED:
            log.info("order %s already has shipping info at WeChat (%s)", order.id, exc)
            return None
        log.warning("upload_shipping_info failed for order %s: %s", order.id, exc)
        return str(exc)
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("upload_shipping_info failed for order %s: %r", order.id, exc)
        return f"网络错误：{type(exc).__name__}"
    return None


def report_shipping(db: Session, order_id: int) -> Order:
    """Report a shipped order (also the console's 重新上报). Already reported: no-op.

    Holds the order lock through the call so two attempts cannot both reach WeChat
    (a second upload would use up the order's one re-ship)."""
    order = lock_order(db, order_id)
    if order.shipping_reported:
        db.commit()
        return order
    if not reporting_enabled() or not needs_report(order):
        raise bad_request("该订单不需要上报发货信息")
    error = _upload(order)
    order.shipping_reported = error is None
    order.shipping_report_error = error[:200] if error else None
    db.commit()
    db.refresh(order)
    return order


def _logistics(order: Order, data: ShipIn) -> tuple[int | None, str | None, str | None]:
    """(logistics_type, express_company, tracking_no) for this shipment; raises 400 when invalid."""
    tracking_no = (data.tracking_no or "").strip() or None
    if not order.is_cash:
        return None, None, tracking_no  # flower orders: unchanged, nothing is reported
    if order.product.kind != "goods":
        return VIRTUAL, None, None
    logistics_type = data.logistics_type or EXPRESS
    if logistics_type not in GOODS_LOGISTICS:
        raise bad_request("请选择发货方式：快递、同城配送或用户自提")
    if logistics_type != EXPRESS:
        return logistics_type, None, tracking_no
    company = (data.express_company or "").strip().upper()
    if company not in EXPRESS_COMPANIES:
        raise bad_request("请选择快递公司")
    if not tracking_no:
        raise bad_request("请填写快递单号")
    return EXPRESS, company, tracking_no


def ship_order(db: Session, order_id: int, data: ShipIn) -> Order:
    from app.services.after_sales import check_clear
    order = lock_order(db, order_id)
    check_clear(db, order)
    if order.status != "pending_shipment":
        raise bad_request("只有待发货的订单可以发货")
    logistics_type, company, tracking_no = _logistics(order, data)
    order.status = "shipped"
    order.logistics_type = logistics_type
    order.express_company = company
    order.tracking_no = tracking_no
    order.shipped_at = datetime.now(UTC)
    db.commit()  # the shipment stands whatever WeChat says next
    db.refresh(order)
    if report_needed(order):
        return report_shipping(db, order.id)
    return order
