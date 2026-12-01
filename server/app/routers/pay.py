from fastapi import APIRouter

from app.config import get_settings
from app.deps import DB, CurrentUser
from app.errors import not_found
from app.schemas import OrderOut
from app.services.payments import lock_user_order, mark_paid
from app.services.presenters import order_out

router = APIRouter(tags=["pay"])


@router.post("/pay/mock/{order_id}/succeed", response_model=OrderOut)
def mock_succeed(order_id: int, db: DB, user: CurrentUser) -> OrderOut:
    """Mock mode only (local dev / tests): pretend WeChat confirmed the payment."""
    if get_settings().WECHAT_PAY_MODE != "mock":
        raise not_found("接口不存在")
    order = lock_user_order(db, user, order_id)
    return order_out(mark_paid(db, order, f"MOCK{order.id}", order.pay_amount, None))
