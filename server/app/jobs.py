"""Periodic jobs, run by deploy/vote-jobs.timer (every minute) and deploy/vote-opc-settle.timer
(every 5 minutes; a month already settled is left as it is, so it settles within minutes of
00:00 Beijing time on the 1st whatever the server's time zone):

    python -m app.jobs close-commissions          close due commissions on/after the 10th (Beijing time)
    python -m app.jobs close-expired                close unpaid cash orders past expire_at
    python -m app.jobs auto-confirm                 confirm receipt of orders shipped AUTO_CONFIRM_DAYS ago
                                                    (vote-jobs.service runs it right after close-expired)
    python -m app.jobs settle-monthly-tiers [--month YYYY-MM]
                                                    settle OPC promoter monthly GMV & next-month tiers
"""

import argparse
import logging
import sys

from sqlalchemy import func, select

from app import pay
from app.db import SessionLocal
from app.models import MonthlyTier
from app.services.opc import check_stat_month, settle_monthly_tiers
from app.services.orders import AUTO_CONFIRM_DAYS, auto_confirm_shipped
from app.services.payments import close_expired


def _stat_month(value: str) -> str:
    # same rule as the admin endpoint and settle_monthly_tiers: YYYY-MM, a month already over
    try:
        return check_stat_month(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.jobs", description="龄花里定时任务")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("close-expired", help="关闭已超时的待付款订单，退回小红花和库存")
    sub.add_parser("auto-confirm", help=f"发货满 {AUTO_CONFIRM_DAYS} 天未确认收货的订单自动确认收货（有售后处理中的跳过）")
    p_opc = sub.add_parser("settle-monthly-tiers", help="核定 OPC 主理人上月归属成交额与次月分润档位")
    p_opc.add_argument("--month", dest="stat_month", type=_stat_month, default=None, help="指定结算月份 YYYY-MM，须是已结束的月份（默认上自然月）")
    sub.add_parser("close-commissions", help="每月 10 日起结算上月及以前的到期分润")
    args = ap.parse_args(argv)
    if args.cmd == "close-commissions":
        from app.services.settlements import close_due
        with SessionLocal() as db:
            result = close_due(db)
            db.commit()
            if result["count"]:
                print(result["message"])
        return 0

    if args.cmd == "settle-monthly-tiers":
        with SessionLocal() as db:
            before = db.scalar(select(func.count()).select_from(MonthlyTier))
            settle_monthly_tiers(db, args.stat_month)
            db.commit()
            added = db.scalar(select(func.count()).select_from(MonthlyTier)) - before
        if added:  # vote-opc-settle.timer runs this every 5 minutes; stay quiet once the month is settled
            print(f"settled {added} OPC monthly tiers")
        return 0

    if args.cmd == "auto-confirm":  # flower orders too: not gated on cash pay being configured
        with SessionLocal() as db:
            confirmed = auto_confirm_shipped(db)
        if confirmed:  # runs every minute; stay quiet in the journal otherwise
            print(f"auto-confirmed {confirmed} orders")
        return 0

    if not pay.pay_available():
        return 0
    with SessionLocal() as db:
        closed = close_expired(db)
    if closed:  # runs every minute; stay quiet in the journal otherwise
        print(f"closed {closed} orders")
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    sys.exit(main())
