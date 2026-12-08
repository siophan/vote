"""Operator console login and account management. Roles determine operational access."""

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.deps import DB, CurrentAdmin
from app.errors import bad_request, not_found
from app.admin_roles import ROLE_TABS
from app.models import AdminAccount, AdminAudit
from app.schemas import (
    AdminAccountIn,
    AdminAccountOut,
    AdminAccountPatch,
    AdminLoginIn,
    AdminLoginOut,
    AdminPasswordChangeIn,
    AdminPasswordResetIn,
)
from app.security import create_admin_token
from app.services import admin_accounts as svc

auth_router = APIRouter(prefix="/admin/auth", tags=["admin"])
router = APIRouter(prefix="/admin", tags=["admin"])

ACCOUNT_NOT_FOUND = "后台账号不存在"
CANNOT_DISABLE_SELF = "不能停用自己的账号"
USE_OWN_PASSWORD_FORM = "修改自己的密码请用「修改密码」"


def account_out(a: AdminAccount) -> AdminAccountOut:
    return AdminAccountOut(
        id=a.id,
        username=a.username, role=a.role, tabs=ROLE_TABS[a.role],
        display_name=a.display_name,
        is_active=a.is_active,
        locked=svc.is_locked(a),
        last_login_at=a.last_login_at,
        created_at=a.created_at,
    )


def _http(e: svc.AdminAccountError) -> HTTPException:
    return HTTPException(status_code=e.status, detail=e.message)


def _login_out(a: AdminAccount) -> AdminLoginOut:
    return AdminLoginOut(token=create_admin_token(a.id, a.token_version), account=account_out(a))


def _account_or_404(db: DB, account_id: int) -> AdminAccount:
    account = db.get(AdminAccount, account_id)
    if account is None:
        raise not_found(ACCOUNT_NOT_FOUND)
    return account


@router.get("/audit")
def audit(db: DB, me: CurrentAdmin, before: int | None = None):
    stmt = select(AdminAudit, AdminAccount.username).join(AdminAccount)
    if before is not None:
        stmt = stmt.where(AdminAudit.id < before)
    return [dict(id=a.id, actor=username, role=a.role, method=a.method, resource=a.resource, created_at=a.created_at)
            for a, username in db.execute(stmt.order_by(AdminAudit.id.desc()).limit(100))]


# ---------- login ----------


@auth_router.post("/login", response_model=AdminLoginOut)
def admin_login(data: AdminLoginIn, db: DB) -> AdminLoginOut:
    try:
        account = svc.authenticate(db, data.username, data.password)
    except svc.AdminAccountError as e:
        db.commit()  # keep the failed-attempt counter / lock
        raise _http(e) from None
    db.commit()
    return _login_out(account)


# ---------- the signed-in account ----------


@router.get("/me", response_model=AdminAccountOut)
def admin_me(me: CurrentAdmin) -> AdminAccountOut:
    return account_out(me)


@router.post("/me/password", response_model=AdminLoginOut)
def admin_change_password(data: AdminPasswordChangeIn, me: CurrentAdmin, db: DB) -> AdminLoginOut:
    """Other sessions of this account are signed out; this one gets a fresh token."""
    try:
        svc.change_own_password(me, data.old_password, data.new_password)
    except svc.AdminAccountError as e:
        raise _http(e) from None
    db.commit()
    return _login_out(me)


# ---------- account management ----------


@router.get("/accounts", response_model=list[AdminAccountOut])
def admin_accounts(db: DB, me: CurrentAdmin) -> list[AdminAccountOut]:
    rows = db.scalars(select(AdminAccount).order_by(AdminAccount.id)).all()
    return [account_out(a) for a in rows]


@router.post("/accounts", response_model=AdminAccountOut, status_code=201)
def admin_create_account(data: AdminAccountIn, db: DB, me: CurrentAdmin) -> AdminAccountOut:
    try:
        account = svc.create_account(db, data.username, data.password, data.display_name)
        account.role = data.role
    except svc.AdminAccountError as e:
        raise _http(e) from None
    db.commit()
    return account_out(account)


@router.patch("/accounts/{account_id}", response_model=AdminAccountOut)
def admin_patch_account(account_id: int, data: AdminAccountPatch, db: DB, me: CurrentAdmin) -> AdminAccountOut:
    account = _account_or_404(db, account_id)
    if data.is_active is False and account.id == me.id:
        raise bad_request(CANNOT_DISABLE_SELF)
    if data.role and account.role != data.role:
        if account.id == me.id:
            raise bad_request("请由其他管理员修改您的岗位")
        account.role = data.role
        account.token_version += 1
    if data.display_name is not None:
        account.display_name = data.display_name.strip() or account.username
    if data.is_active is not None:
        svc.set_active(account, data.is_active)
    db.commit()
    return account_out(account)


@router.post("/accounts/{account_id}/password", response_model=AdminAccountOut)
def admin_reset_password(account_id: int, data: AdminPasswordResetIn, db: DB, me: CurrentAdmin) -> AdminAccountOut:
    """Set another account's password (also unlocks it and signs out its sessions)."""
    account = _account_or_404(db, account_id)
    if account.id == me.id:
        raise bad_request(USE_OWN_PASSWORD_FORM)
    try:
        svc.set_password(account, data.new_password)
    except svc.AdminAccountError as e:
        raise _http(e) from None
    db.commit()
    return account_out(account)
