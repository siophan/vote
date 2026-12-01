"""Periodic jobs, run by deploy/vote-jobs.timer (every minute):

    python -m app.jobs close-expired     close unpaid cash orders past expire_at

Does nothing while no pay client is available (off mode without merchant config).
"""

import argparse
import logging
import sys

from app import pay
from app.db import SessionLocal
from app.services.payments import close_expired


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.jobs", description="龄花里定时任务")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("close-expired", help="关闭已超时的待付款订单，退回小红花和库存")
    ap.parse_args(argv)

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
