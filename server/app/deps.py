from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.db import get_db
from app.admin_roles import permitted
from app.models import AdminAccount, AdminAudit, User
from app.security import decode_admin_token, decode_token

DB = Annotated[Session, Depends(get_db)]


def _bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def get_optional_user(db: DB, authorization: Annotated[str | None, Header()] = None) -> User | None:
    token = _bearer(authorization)
    if not token:
        return None
    user_id = decode_token(token)
    if user_id is None:
        return None
    user = db.get(User, user_id)
    return user if user is not None and user.deleted_at is None else None


def get_current_user(db: DB, authorization: Annotated[str | None, Header()] = None) -> User:
    token = _bearer(authorization)
    user_id = decode_token(token) if token else None
    user = db.get(User, user_id) if user_id is not None else None
    if user is None or user.deleted_at is not None:
        raise HTTPException(status_code=401, detail="请先登录")
    return user


ADMIN_LOGIN_REQUIRED = "登录已失效，请重新登录"


def _record_audit(db: Session, audit: AdminAudit, status: int | None) -> None:
    """Make sure the write is in the audit log, with its HTTP status when it failed.

    The row normally commits with the handler's own transaction. When it did not (the
    handler raised, rolled back or never committed), the session is rolled back and the row
    is written on its own, so refused and failed attempts are kept too."""
    if inspect(audit).persistent:
        return  # committed with the handler's work
    resource = audit.resource if status is None else f"{audit.resource} [{status}]"
    db.rollback()  # whatever the handler left uncommitted was not going to be saved
    db.add(AdminAudit(actor_id=audit.actor_id, role=audit.role, method=audit.method, resource=resource[:255]))
    db.commit()


def get_current_admin(
    request: Request, db: DB, authorization: Annotated[str | None, Header()] = None
) -> Iterator[AdminAccount]:
    token = _bearer(authorization)
    claims = decode_admin_token(token) if token else None
    account = db.get(AdminAccount, claims[0]) if claims else None
    if account is None or not account.is_active or account.token_version != claims[1]:
        raise HTTPException(status_code=401, detail=ADMIN_LOGIN_REQUIRED)
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        audit = None
    else:
        # Handlers may still edit `resource` (e.g. adding the amount) before they commit.
        audit = AdminAudit(actor_id=account.id, role=account.role, method=request.method,
                           resource=request.url.path.split("/admin/", 1)[-1][:255])
    path = request.scope["route"].path.split("/admin/", 1)[-1]
    if not permitted(account.role, path, request.path_params):
        if audit is not None:
            _record_audit(db, audit, 403)
        raise HTTPException(status_code=403, detail="当前岗位无此权限")
    if audit is None:
        yield account
        return
    db.add(audit)
    try:
        yield account
    except Exception as exc:
        _record_audit(db, audit, exc.status_code if isinstance(exc, HTTPException) else 500)
        raise
    _record_audit(db, audit, None)


CurrentUser = Annotated[User, Depends(get_current_user)]
OptionalUser = Annotated[User | None, Depends(get_optional_user)]
CurrentAdmin = Annotated[AdminAccount, Depends(get_current_admin)]
