"""Operator console accounts: creation, login (with lockout), passwords, enable/disable.

Rule violations raise AdminAccountError with a user-facing message; routers turn it
into HTTP 400 (401 for login failures, 409 for a taken username).
"""

import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AdminAccount
from app.security import DUMMY_PASSWORD_HASH, hash_password, verify_password

MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15
PASSWORD_MIN, PASSWORD_MAX = 8, 128
USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,32}$")

LOGIN_FAILED = "用户名或密码错误"
LOCKED = f"密码连续输错 {MAX_FAILED_LOGINS} 次，账号已锁定 {LOCK_MINUTES} 分钟，请稍后再试"
DISABLED = "账号已停用，请联系其他管理员"
USERNAME_RULE = "用户名为 3-32 位小写字母、数字或 _ . -"
USERNAME_TAKEN = "用户名已存在"
PASSWORD_RULE = f"密码长度需在 {PASSWORD_MIN}-{PASSWORD_MAX} 位之间"
OLD_PASSWORD_WRONG = "原密码不正确"
SAME_PASSWORD = "新密码不能和原密码相同"


class AdminAccountError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(dt: datetime | None) -> datetime | None:
    # SQLite hands back naive datetimes; everything stored is UTC.
    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


def is_locked(account: AdminAccount, now: datetime | None = None) -> bool:
    locked_until = _aware(account.locked_until)
    return locked_until is not None and locked_until > (now or _now())


def normalize_username(username: str) -> str:
    username = username.strip().lower()
    if not USERNAME_RE.match(username):
        raise AdminAccountError(USERNAME_RULE)
    return username


def check_password_rule(password: str) -> None:
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        raise AdminAccountError(PASSWORD_RULE)


def get_by_username(db: Session, username: str) -> AdminAccount | None:
    return db.scalar(select(AdminAccount).where(AdminAccount.username == username.strip().lower()))


def create_account(db: Session, username: str, password: str, display_name: str = "") -> AdminAccount:
    username = normalize_username(username)
    check_password_rule(password)
    if get_by_username(db, username) is not None:
        raise AdminAccountError(USERNAME_TAKEN, status=409)
    account = AdminAccount(
        username=username,
        display_name=display_name.strip() or username,
        password_hash=hash_password(password),
    )
    db.add(account)
    db.flush()
    return account


def authenticate(db: Session, username: str, password: str) -> AdminAccount:
    """Return the account on success; raise AdminAccountError(status=401) otherwise.

    Failed attempts are counted per account and committed by the caller even on failure.
    The account row is locked (and re-read) first, so concurrent attempts are counted one
    after another: N parallel wrong passwords count N and lock at MAX_FAILED_LOGINS.
    """
    account = db.scalar(
        select(AdminAccount).where(AdminAccount.username == username.strip().lower())
        .with_for_update().execution_options(populate_existing=True)
    )
    if account is None:
        verify_password(password, DUMMY_PASSWORD_HASH)
        raise AdminAccountError(LOGIN_FAILED, status=401)
    now = _now()
    if is_locked(account, now):
        raise AdminAccountError(LOCKED, status=401)
    if not verify_password(password, account.password_hash):
        account.failed_logins += 1
        if account.failed_logins >= MAX_FAILED_LOGINS:
            account.failed_logins = 0
            account.locked_until = now + timedelta(minutes=LOCK_MINUTES)
            raise AdminAccountError(LOCKED, status=401)
        raise AdminAccountError(LOGIN_FAILED, status=401)
    if not account.is_active:
        raise AdminAccountError(DISABLED, status=401)
    account.failed_logins = 0
    account.locked_until = None
    account.last_login_at = now
    return account


def set_password(account: AdminAccount, new_password: str) -> None:
    """Set a new password, unlock the account and sign out its existing sessions."""
    check_password_rule(new_password)
    account.password_hash = hash_password(new_password)
    account.token_version += 1
    account.failed_logins = 0
    account.locked_until = None


def change_own_password(account: AdminAccount, old_password: str, new_password: str) -> None:
    if not verify_password(old_password, account.password_hash):
        raise AdminAccountError(OLD_PASSWORD_WRONG)
    if old_password == new_password:
        raise AdminAccountError(SAME_PASSWORD)
    set_password(account, new_password)


def set_active(account: AdminAccount, active: bool) -> None:
    if account.is_active == active:
        return
    account.is_active = active
    if not active:
        account.token_version += 1

