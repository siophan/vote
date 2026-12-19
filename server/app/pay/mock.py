"""Mock pay client (WECHAT_PAY_MODE=mock; local dev and tests only).

"Paid" lives on the pay row in `payments`, not in memory, so API workers and
the jobs process all see the same state.
"""

from collections.abc import Mapping
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Payment
from app.pay import NotifyError, TradeState


class MockPayClient:
    def __init__(self, db: Session):
        self.db = db

    def prepay(
        self, out_trade_no: str, description: str, amount: int, openid: str, time_expire: datetime
    ) -> str:
        return f"mock_prepay_{out_trade_no}"

    def pay_params(self, prepay_id: str) -> dict:
        return {
            "timeStamp": "0",
            "nonceStr": "mock",
            "package": f"prepay_id={prepay_id}",
            "signType": "RSA",
            "paySign": "mock",
        }

    def query(self, out_trade_no: str) -> TradeState:
        row = self.db.scalar(
            select(Payment).where(Payment.kind == "pay", Payment.out_no == out_trade_no)
        )
        if row is None:
            return TradeState("NOTPAY", None, None)
        if row.status == "success":
            return TradeState("SUCCESS", row.wx_id or f"mock_tx_{out_trade_no}", row.amount)
        return TradeState("NOTPAY", None, row.amount)

    def close(self, out_trade_no: str) -> None:
        return None

    def refund(self, out_trade_no: str, out_refund_no: str, amount: int, *, total: int | None = None) -> str:
        return "SUCCESS"

    def parse_notify(self, headers: Mapping[str, str], body: bytes) -> dict:
        raise NotifyError("mock 模式不接收回调")
