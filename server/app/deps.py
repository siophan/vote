from typing import Annotated

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import AdminAccount, User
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


def get_current_admin(db: DB, authorization: Annotated[str | None, Header()] = None) -> AdminAccount:
    token = _bearer(authorization)
    claims = decode_admin_token(token) if token else None
    account = db.get(AdminAccount, claims[0]) if claims else None
    if account is None or not account.is_active or account.token_version != claims[1]:
        raise HTTPException(status_code=401, detail=ADMIN_LOGIN_REQUIRED)
    return account


CurrentUser = Annotated[User, Depends(get_current_user)]
OptionalUser = Annotated[User | None, Depends(get_optional_user)]
CurrentAdmin = Annotated[AdminAccount, Depends(get_current_admin)]
