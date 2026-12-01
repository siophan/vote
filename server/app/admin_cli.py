"""Create or recover operator console accounts from the server shell.

    uv run python -m app.admin_cli create <username> [--name 显示名]
    uv run python -m app.admin_cli reset-password <username>
    uv run python -m app.admin_cli list

The password is typed at a hidden prompt (twice). For scripts, `--password-stdin`
reads it from the first line of stdin instead. `reset-password` also re-enables
and unlocks the account, so it doubles as the way back in when nobody can log in.
"""

import argparse
import getpass
import sys

from sqlalchemy import select

from app.db import SessionLocal
from app.models import AdminAccount
from app.services import admin_accounts as svc


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\n")
    first = getpass.getpass("密码：")
    if getpass.getpass("再输一次：") != first:
        raise svc.AdminAccountError("两次输入的密码不一致")
    return first


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.admin_cli", description="龄花里运营后台账号")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create", help="新建后台账号")
    c.add_argument("username")
    c.add_argument("--name", default="", help="显示名，默认同用户名")
    c.add_argument("--password-stdin", action="store_true")
    r = sub.add_parser("reset-password", help="重置密码，同时启用并解锁账号")
    r.add_argument("username")
    r.add_argument("--password-stdin", action="store_true")
    sub.add_parser("list", help="列出后台账号")
    args = ap.parse_args(argv)

    with SessionLocal() as db:
        try:
            if args.cmd == "list":
                for a in db.scalars(select(AdminAccount).order_by(AdminAccount.id)):
                    state = "启用" if a.is_active else "停用"
                    print(f"{a.id}\t{a.username}\t{a.display_name}\t{state}\t最后登录 {a.last_login_at or '-'}")
                return 0
            if args.cmd == "create":
                svc.normalize_username(args.username)
                account = svc.create_account(db, args.username, _read_password(args.password_stdin), args.name)
                db.commit()
                print(f"已创建后台账号 {account.username}")
                return 0
            account = svc.get_by_username(db, args.username)
            if account is None:
                raise svc.AdminAccountError("后台账号不存在")
            svc.set_password(account, _read_password(args.password_stdin))
            svc.set_active(account, True)
            db.commit()
            print(f"已重置 {account.username} 的密码")
            return 0
        except svc.AdminAccountError as e:
            print(e.message, file=sys.stderr)
            return 1


if __name__ == "__main__":
    sys.exit(main())
